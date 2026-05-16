"""
PDF Extractor Module
Handles raw PDF parsing using pdfplumber, extracting tables, text, and metadata.
"""

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import pdfplumber

logger = logging.getLogger(__name__)


@dataclass
class RawTable:
    """Represents a raw table extracted from a single PDF page."""
    page_number: int
    rows: List[List[Optional[str]]]
    bbox: Optional[Tuple[float, float, float, float]] = None  # (x0, y0, x1, y1)


@dataclass
class RawPage:
    """Represents parsed content from a single PDF page."""
    page_number: int
    text: str
    tables: List[RawTable] = field(default_factory=list)


@dataclass
class DocumentMetadata:
    """Cover-page metadata extracted from a 10-K filing."""
    source_file: str
    company_name: Optional[str] = None
    cik: Optional[str] = None
    fiscal_year_end: Optional[str] = None
    extraction_timestamp: str = ""


class PDFExtractor:
    """
    Extracts raw content (pages, tables, metadata) from a PDF file.
    """

    # Regex patterns for 10-K cover page fields
    _CIK_PATTERNS = [
        re.compile(r"(?:CIK|Central\s+Index\s+Key)[:\s#]+(\d{7,10})", re.IGNORECASE),
        re.compile(r"CIK\s*(?:No\.?|Number)?[:\s#]+(\d{7,10})", re.IGNORECASE),
        re.compile(r"\b(\d{7,10})\b"),  # fallback: any long numeric sequence
    ]
    _FISCAL_YEAR_PATTERNS = [
        re.compile(
            r"(?:fiscal\s+year\s+(?:ended?|ending)|for\s+the\s+year\s+ended?)[:\s]+([A-Za-z]+\s+\d{1,2},?\s+\d{4})",
            re.IGNORECASE,
        ),
        re.compile(
            r"(?:year\s+ended?)[:\s]+([A-Za-z]+\s+\d{1,2},?\s+\d{4})",
            re.IGNORECASE,
        ),
        re.compile(r"December\s+31,?\s+(\d{4})", re.IGNORECASE),
        re.compile(r"(?:fiscal\s+year\s+end)[:\s]+(\d{4})", re.IGNORECASE),
    ]
    _COMPANY_PATTERNS = [
        re.compile(
            r"(?:registrant|exact\s+name\s+of\s+registrant)[:\s]+([A-Z][A-Za-z0-9\s,\.&\-]+(?:Inc\.?|Corp\.?|LLC|Ltd\.?|Company|Co\.)?)",
            re.IGNORECASE,
        ),
    ]

    def __init__(self, file_path: str) -> None:
        self.file_path = file_path
        self.source_file = file_path.split("/")[-1]

    def extract_pages(self) -> List[RawPage]:
        """
        Open PDF and extract text + tables from every page.
        Returns a list of RawPage objects.
        """
        pages: List[RawPage] = []

        with pdfplumber.open(self.file_path) as pdf:
            logger.debug("Opened PDF: %s (%d pages)", self.source_file, len(pdf.pages))

            for page in pdf.pages:
                page_num = page.page_number  # 1-indexed

                # Extract full text
                raw_text = page.extract_text() or ""

                # Extract tables using pdfplumber's table finder
                raw_tables = self._extract_tables_from_page(page)

                pages.append(
                    RawPage(
                        page_number=page_num,
                        text=raw_text,
                        tables=raw_tables,
                    )
                )

        return pages

    def _extract_tables_from_page(self, page: Any) -> List[RawTable]:
        """
        Extract all tables from a single pdfplumber page object.
        Falls back from settings-based detection to default detection.
        """
        raw_tables: List[RawTable] = []

        try:
            # Try with explicit settings first for higher accuracy
            table_settings = {
                "vertical_strategy": "lines",
                "horizontal_strategy": "lines",
                "snap_tolerance": 3,
                "join_tolerance": 3,
                "edge_min_length": 3,
                "min_words_vertical": 3,
                "min_words_horizontal": 1,
            }
            found = page.find_tables(table_settings=table_settings)

            if not found:
                # Fallback: use text-alignment based strategy
                table_settings["vertical_strategy"] = "text"
                table_settings["horizontal_strategy"] = "text"
                found = page.find_tables(table_settings=table_settings)

            for tbl in found:
                extracted = tbl.extract()
                if extracted and len(extracted) > 1:
                    raw_tables.append(
                        RawTable(
                            page_number=page.page_number,
                            rows=self._normalize_rows(extracted),
                            bbox=tbl.bbox,
                        )
                    )

        except Exception as exc:
            logger.warning(
                "Table extraction failed on page %d of %s: %s",
                page.page_number,
                self.source_file,
                exc,
            )
            # Last-resort: try the simple extract_tables()
            try:
                simple_tables = page.extract_tables() or []
                for tbl_data in simple_tables:
                    if tbl_data and len(tbl_data) > 1:
                        raw_tables.append(
                            RawTable(
                                page_number=page.page_number,
                                rows=self._normalize_rows(tbl_data),
                            )
                        )
            except Exception as inner_exc:
                logger.warning(
                    "Fallback table extraction also failed on page %d: %s",
                    page.page_number,
                    inner_exc,
                )

        return raw_tables

    @staticmethod
    def _normalize_rows(
        raw: List[List[Optional[str]]],
    ) -> List[List[Optional[str]]]:
        """Clean up raw cell values: strip whitespace, unify None."""
        normalized = []
        for row in raw:
            cleaned = []
            for cell in row:
                if cell is None:
                    cleaned.append(None)
                else:
                    cleaned.append(str(cell).strip().replace("\n", " "))
            normalized.append(cleaned)
        return normalized

    # ------------------------------------------------------------------
    # Metadata extraction
    # ------------------------------------------------------------------

    def extract_metadata(self, pages: List[RawPage]) -> DocumentMetadata:
        """
        Attempt to extract cover-page metadata from the first few pages.
        """
        meta = DocumentMetadata(source_file=self.source_file)

        # Search the first 5 pages for cover data
        cover_text = "\n".join(p.text for p in pages[:5])

        meta.company_name = self._find_company_name(cover_text)
        meta.cik = self._find_cik(cover_text)
        meta.fiscal_year_end = self._find_fiscal_year_end(cover_text)

        logger.debug(
            "Metadata for %s — company=%s, cik=%s, fy_end=%s",
            self.source_file,
            meta.company_name,
            meta.cik,
            meta.fiscal_year_end,
        )
        return meta

    def _find_company_name(self, text: str) -> Optional[str]:
        for pattern in self._COMPANY_PATTERNS:
            match = pattern.search(text)
            if match:
                return match.group(1).strip()

        # Heuristic: first ALL-CAPS line in the document that looks like a company name
        for line in text.splitlines():
            line = line.strip()
            if (
                len(line) > 5
                and line.isupper()
                and not any(d.isdigit() for d in line)
                and len(line.split()) <= 8
            ):
                return line.title()

        return None

    def _find_cik(self, text: str) -> Optional[str]:
        for pattern in self._CIK_PATTERNS[:-1]:  # skip fallback
            match = pattern.search(text)
            if match:
                return match.group(1).strip()
        return None

    def _find_fiscal_year_end(self, text: str) -> Optional[str]:
        for pattern in self._FISCAL_YEAR_PATTERNS:
            match = pattern.search(text)
            if match:
                return match.group(1).strip()
        return None

    # ------------------------------------------------------------------
    # Footnote extraction
    # ------------------------------------------------------------------

    def extract_footnotes(self, pages: List[RawPage]) -> List[Dict[str, Any]]:
        """
        Extract footnote blocks from page text.
        Footnotes are identified by common markers: (1), ¹, Note:, * etc.
        """
        footnotes: List[Dict[str, Any]] = []
        footnote_pattern = re.compile(
            r"(?:^|\n)"
            r"(?:\(?\d+\)?[\.\)]\s+|\*+\s*|Note\s*\d*[:\-]\s*|"
            r"[\u00b9\u00b2\u00b3\u2070-\u2079]\s*)"  # superscript digits
            r"(.{20,500})",
            re.DOTALL,
        )

        for page in pages:
            if not page.text:
                continue
            for match in footnote_pattern.finditer(page.text):
                text_fragment = match.group(1).strip().replace("\n", " ")
                if len(text_fragment) >= 20:
                    footnotes.append(
                        {
                            "source_file": self.source_file,
                            "page_number": page.page_number,
                            "footnote_text": text_fragment[:2000],  # cap length
                        }
                    )

        logger.debug("Extracted %d footnote(s) from %s", len(footnotes), self.source_file)
        return footnotes
