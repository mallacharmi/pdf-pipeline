"""
Table Reconstructor Module
Handles merging of multi-page tables and cleanup of complex header structures.
"""

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from src.extractor import RawPage, RawTable

logger = logging.getLogger(__name__)


@dataclass
class LogicalTable:
    """
    A fully reconstructed logical table, potentially stitched from multiple pages.
    """
    source_file: str
    start_page: int
    rows: List[List[Optional[str]]]
    headers: List[str] = field(default_factory=list)
    end_page: Optional[int] = None

    @property
    def page_number(self) -> int:
        return self.start_page

    def to_list_of_dicts(self) -> List[Dict[str, Any]]:
        """Convert to list of dicts using headers as keys."""
        if not self.headers or len(self.rows) < 2:
            return [
                {f"col_{i}": cell for i, cell in enumerate(row)}
                for row in self.rows
            ]
        data_rows = self.rows[1:] if self._first_row_is_header() else self.rows
        result = []
        for row in data_rows:
            # Pad or truncate row to match header count
            padded = list(row) + [None] * max(0, len(self.headers) - len(row))
            padded = padded[: len(self.headers)]
            result.append(dict(zip(self.headers, padded)))
        return result

    def to_list_of_lists(self) -> List[List[Optional[str]]]:
        return self.rows

    def _first_row_is_header(self) -> bool:
        if not self.rows:
            return False
        first = [c for c in self.rows[0] if c]
        return bool(first)


class TableReconstructor:
    """
    Takes raw per-page tables and reconstructs logical tables,
    including stitching tables that span multiple pages.
    """

    # Threshold: % of first-column values shared between consecutive tables
    # to consider them a continuation of the same logical table.
    STITCH_SIMILARITY_THRESHOLD = 0.4
    # Maximum column-count difference allowed to consider tables continuations
    MAX_COL_COUNT_DIFF = 2

    def __init__(self, source_file: str) -> None:
        self.source_file = source_file

    def reconstruct(self, pages: List[RawPage]) -> List[LogicalTable]:
        """
        Main entry point. Given ordered page data, return logical tables.
        """
        # Flatten all raw tables in page order
        all_raw: List[RawTable] = []
        for page in pages:
            all_raw.extend(page.tables)

        if not all_raw:
            logger.debug("No raw tables found in %s", self.source_file)
            return []

        logical_tables = self._stitch_pages(all_raw)
        logger.info(
            "Reconstructed %d logical table(s) from %d raw table(s) in %s",
            len(logical_tables),
            len(all_raw),
            self.source_file,
        )
        return logical_tables

    # ------------------------------------------------------------------
    # Multi-page stitching
    # ------------------------------------------------------------------

    def _stitch_pages(self, raw_tables: List[RawTable]) -> List[LogicalTable]:
        """
        Iterate through raw tables sequentially and merge those that
        appear to be continuations of each other across pages.
        """
        if not raw_tables:
            return []

        logical: List[LogicalTable] = []
        current = self._to_logical(raw_tables[0])

        for raw in raw_tables[1:]:
            if self._is_continuation(current, raw):
                current = self._merge(current, raw)
                logger.debug(
                    "Stitched table from page %d into table starting on page %d",
                    raw.page_number,
                    current.start_page,
                )
            else:
                logical.append(current)
                current = self._to_logical(raw)

        logical.append(current)
        return logical

    def _to_logical(self, raw: RawTable) -> LogicalTable:
        """Convert a RawTable to a LogicalTable."""
        rows = self._clean_rows(raw.rows)
        headers = self._extract_headers(rows)
        return LogicalTable(
            source_file=self.source_file,
            start_page=raw.page_number,
            end_page=raw.page_number,
            rows=rows,
            headers=headers,
        )

    def _is_continuation(self, current: LogicalTable, candidate: RawTable) -> bool:
        """
        Determine if `candidate` is a continuation of `current`.
        Criteria:
          1. They are on consecutive (or same) pages.
          2. Column counts are similar.
          3. The candidate shares many first-column values with current (column-split)
             OR the candidate's header row matches current's header (row-continuation).
        """
        # Must be on the same or adjacent page
        if candidate.page_number > (current.end_page or current.start_page) + 2:
            return False

        candidate_rows = self._clean_rows(candidate.rows)
        if not candidate_rows or not current.rows:
            return False

        current_ncols = self._modal_col_count(current.rows)
        candidate_ncols = self._modal_col_count(candidate_rows)

        # --- Row-continuation: same number of columns, header repeats ---
        if abs(current_ncols - candidate_ncols) <= self.MAX_COL_COUNT_DIFF:
            if self._headers_match(current.rows, candidate_rows):
                return True

        # --- Column-split continuation: first column values overlap ---
        if abs(current_ncols - candidate_ncols) <= self.MAX_COL_COUNT_DIFF + 2:
            similarity = self._first_col_similarity(current.rows, candidate_rows)
            if similarity >= self.STITCH_SIMILARITY_THRESHOLD:
                return True

        return False

    def _merge(self, current: LogicalTable, raw: RawTable) -> LogicalTable:
        """
        Merge a continuation RawTable into the current LogicalTable.
        Handles both row-continuation and column-split cases.
        """
        candidate_rows = self._clean_rows(raw.rows)

        current_ncols = self._modal_col_count(current.rows)
        candidate_ncols = self._modal_col_count(candidate_rows)

        if self._headers_match(current.rows, candidate_rows):
            # Row-continuation: skip the repeated header and append data rows
            data_rows = candidate_rows[1:] if len(candidate_rows) > 1 else candidate_rows
            merged_rows = current.rows + data_rows
        elif candidate_ncols > current_ncols:
            # Column-split: add extra columns to existing rows by matching first col
            merged_rows = self._merge_columns(current.rows, candidate_rows)
        else:
            # Fallback: simple row append
            merged_rows = current.rows + candidate_rows

        return LogicalTable(
            source_file=self.source_file,
            start_page=current.start_page,
            end_page=raw.page_number,
            rows=merged_rows,
            headers=self._extract_headers(merged_rows),
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _clean_rows(
        rows: List[List[Optional[str]]],
    ) -> List[List[Optional[str]]]:
        """Remove fully empty rows and normalise None to empty string."""
        cleaned = []
        for row in rows:
            # Replace None with empty string
            norm = [c if c is not None else "" for c in row]
            # Skip rows that are entirely empty
            if any(c.strip() for c in norm):
                cleaned.append(norm)
        return cleaned

    @staticmethod
    def _modal_col_count(rows: List[List[Optional[str]]]) -> int:
        """Return the most common column count across rows."""
        if not rows:
            return 0
        counts: Dict[int, int] = {}
        for row in rows:
            n = len(row)
            counts[n] = counts.get(n, 0) + 1
        return max(counts, key=counts.get)

    @staticmethod
    def _extract_headers(rows: List[List[Optional[str]]]) -> List[str]:
        """Use the first non-empty row as header labels."""
        for row in rows:
            labels = [c.strip() if c else "" for c in row]
            if any(labels):
                # Deduplicate header names
                seen: Dict[str, int] = {}
                unique = []
                for label in labels:
                    key = label or "col"
                    if key in seen:
                        seen[key] += 1
                        unique.append(f"{key}_{seen[key]}")
                    else:
                        seen[key] = 0
                        unique.append(key)
                return unique
        return []

    @staticmethod
    def _headers_match(
        rows_a: List[List[Optional[str]]],
        rows_b: List[List[Optional[str]]],
    ) -> bool:
        """Check whether the first rows of two tables are identical (repeated header)."""
        if not rows_a or not rows_b:
            return False
        header_a = [c.strip().lower() if c else "" for c in rows_a[0]]
        header_b = [c.strip().lower() if c else "" for c in rows_b[0]]
        if not header_a or not header_b:
            return False
        # At least 60 % of non-empty cells must match
        min_len = min(len(header_a), len(header_b))
        matches = sum(
            1
            for a, b in zip(header_a[:min_len], header_b[:min_len])
            if a and b and a == b
        )
        non_empty = sum(1 for a in header_a[:min_len] if a)
        if non_empty == 0:
            return False
        return (matches / non_empty) >= 0.6

    @staticmethod
    def _first_col_similarity(
        rows_a: List[List[Optional[str]]],
        rows_b: List[List[Optional[str]]],
    ) -> float:
        """
        Compute Jaccard similarity of first-column values between two tables.
        Skips the header row (index 0) of each.
        """
        col_a = {
            (r[0] or "").strip().lower()
            for r in rows_a[1:]
            if r and (r[0] or "").strip()
        }
        col_b = {
            (r[0] or "").strip().lower()
            for r in rows_b[1:]
            if r and (r[0] or "").strip()
        }
        if not col_a or not col_b:
            return 0.0
        intersection = col_a & col_b
        union = col_a | col_b
        return len(intersection) / len(union) if union else 0.0

    @staticmethod
    def _merge_columns(
        base_rows: List[List[Optional[str]]],
        extra_rows: List[List[Optional[str]]],
    ) -> List[List[Optional[str]]]:
        """
        Merge extra columns from `extra_rows` into `base_rows` by
        matching on the first-column value (row label).
        """
        # Build lookup: first-col value -> extra columns (skip first col)
        extra_map: Dict[str, List[Optional[str]]] = {}
        for row in extra_rows:
            if row:
                key = (row[0] or "").strip().lower()
                extra_map[key] = row[1:]

        merged = []
        for row in base_rows:
            if not row:
                merged.append(row)
                continue
            key = (row[0] or "").strip().lower()
            extra = extra_map.get(key, [])
            merged.append(list(row) + extra)

        return merged
