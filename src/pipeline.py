"""
Pipeline Orchestrator
Coordinates extraction, reconstruction, quality scoring, and loading.
"""

import json
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, List

from src.extractor import PDFExtractor
from src.loader import (
    ParquetLoader,
    SQLiteLoader,
    table_to_json,
    utc_now_iso,
)
from src.quality import compute_confidence
from src.reconstructor import TableReconstructor

logger = logging.getLogger(__name__)


class PDFExtractionPipeline:
    """
    End-to-end ETL pipeline for financial PDF documents.

    Steps per file:
      1. Extract pages (text + raw tables + metadata + footnotes)
      2. Reconstruct logical tables (multi-page stitching)
      3. Compute confidence score per table
      4. Filter tables by confidence threshold
      5. Load to SQLite or Parquet
      6. Generate run_summary.json
    """

    SUMMARY_FILENAME = "run_summary.json"

    def __init__(
        self,
        input_dir: str,
        output_dir: str,
        output_format: str,
        confidence_threshold: float = 0.0,
    ) -> None:
        self.input_dir = input_dir
        self.output_dir = output_dir
        self.output_format = output_format
        self.confidence_threshold = confidence_threshold

        # Run-level metrics
        self._total_files = 0
        self._files_with_errors: List[str] = []
        self._total_tables = 0
        self._tables_below_threshold = 0
        self._all_confidence_scores: List[float] = []
        self._run_timestamp = utc_now_iso()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def run(self) -> None:
        """Execute the full pipeline."""
        pdf_files = self._discover_pdfs()
        if not pdf_files:
            logger.warning("No PDF files found in: %s", self.input_dir)
            self._write_summary()
            return

        logger.info("Found %d PDF file(s) to process.", len(pdf_files))

        # Initialise the data loader
        sqlite_loader: SQLiteLoader = None
        parquet_loader: ParquetLoader = None

        if self.output_format == "sqlite":
            sqlite_loader = SQLiteLoader(self.output_dir)
            sqlite_loader.initialize()
        else:
            parquet_loader = ParquetLoader(self.output_dir)

        # Process each PDF
        for pdf_path in pdf_files:
            self._total_files += 1
            filename = os.path.basename(pdf_path)
            logger.info("Processing [%d/%d]: %s", self._total_files, len(pdf_files), filename)

            try:
                self._process_file(
                    pdf_path=pdf_path,
                    sqlite_loader=sqlite_loader,
                    parquet_loader=parquet_loader,
                )
            except Exception as exc:
                logger.error("Failed to process %s: %s", filename, exc, exc_info=True)
                self._files_with_errors.append(filename)

        # Flush Parquet buffers
        if parquet_loader is not None:
            parquet_loader.flush()

        # Write run summary
        self._write_summary()

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _discover_pdfs(self) -> List[str]:
        """Return sorted list of absolute paths to PDF files in input_dir."""
        paths = []
        for fname in sorted(os.listdir(self.input_dir)):
            if fname.lower().endswith(".pdf"):
                paths.append(os.path.join(self.input_dir, fname))
        return paths

    def _process_file(
        self,
        pdf_path: str,
        sqlite_loader: SQLiteLoader,
        parquet_loader: ParquetLoader,
    ) -> None:
        """Full extraction + load for a single PDF file."""
        extraction_timestamp = utc_now_iso()
        filename = os.path.basename(pdf_path)

        # ── 1. Extract ──────────────────────────────────────────────
        extractor = PDFExtractor(pdf_path)
        pages = extractor.extract_pages()

        raw_metadata = extractor.extract_metadata(pages)
        raw_metadata.extraction_timestamp = extraction_timestamp

        footnotes = extractor.extract_footnotes(pages)

        # ── 2. Reconstruct tables ────────────────────────────────────
        reconstructor = TableReconstructor(source_file=filename)
        logical_tables = reconstructor.reconstruct(pages)

        # ── 3. Score + filter tables ─────────────────────────────────
        table_records: List[Dict[str, Any]] = []
        for tbl in logical_tables:
            score = compute_confidence(tbl)
            self._all_confidence_scores.append(score)
            self._total_tables += 1

            if score < self.confidence_threshold:
                self._tables_below_threshold += 1
                logger.debug(
                    "Table on page %d of %s excluded (score=%.3f < threshold=%.3f)",
                    tbl.start_page,
                    filename,
                    score,
                    self.confidence_threshold,
                )
                continue

            table_records.append(
                {
                    "source_file": filename,
                    "page_number": tbl.page_number,
                    "table_json": table_to_json(tbl.to_list_of_lists()),
                    "confidence_score": round(score, 6),
                }
            )

        # ── 4. Build metadata record ─────────────────────────────────
        metadata_record = {
            "source_file": raw_metadata.source_file,
            "company_name": raw_metadata.company_name,
            "cik": raw_metadata.cik,
            "fiscal_year_end": raw_metadata.fiscal_year_end,
            "extraction_timestamp": raw_metadata.extraction_timestamp,
        }

        # ── 5. Load ──────────────────────────────────────────────────
        if sqlite_loader is not None:
            sqlite_loader.insert_metadata([metadata_record])
            sqlite_loader.insert_tables(table_records)
            sqlite_loader.insert_footnotes(footnotes)
        else:
            parquet_loader.buffer_metadata([metadata_record])
            parquet_loader.buffer_tables(table_records)
            parquet_loader.buffer_footnotes(footnotes)

        logger.info(
            "Completed %s — tables: %d extracted, %d saved (threshold=%.2f)",
            filename,
            len(logical_tables),
            len(table_records),
            self.confidence_threshold,
        )

    def _write_summary(self) -> None:
        """Write run_summary.json to the output directory."""
        avg_score = (
            sum(self._all_confidence_scores) / len(self._all_confidence_scores)
            if self._all_confidence_scores
            else 0.0
        )

        summary = {
            "total_files_processed": self._total_files,
            "files_with_errors": self._files_with_errors,
            "total_tables_extracted": self._total_tables,
            "tables_below_threshold": self._tables_below_threshold,
            "average_confidence_score": round(avg_score, 6),
            "run_timestamp": self._run_timestamp,
        }

        summary_path = os.path.join(self.output_dir, self.SUMMARY_FILENAME)
        with open(summary_path, "w", encoding="utf-8") as fh:
            json.dump(summary, fh, indent=2, ensure_ascii=False)

        logger.info("Run summary written to: %s", summary_path)
        logger.info("=" * 60)
        logger.info("SUMMARY")
        logger.info("  Files processed:        %d", summary["total_files_processed"])
        logger.info("  Files with errors:      %d", len(self._files_with_errors))
        logger.info("  Total tables extracted: %d", summary["total_tables_extracted"])
        logger.info("  Tables below threshold: %d", summary["tables_below_threshold"])
        logger.info("  Avg confidence score:   %.4f", avg_score)
        logger.info("=" * 60)
