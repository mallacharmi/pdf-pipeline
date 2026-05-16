"""
Data Quality Module
Computes a heuristic confidence score (0.0–1.0) for each extracted table.
"""

import logging
import re
import unicodedata
from typing import List, Optional

from src.reconstructor import LogicalTable

logger = logging.getLogger(__name__)

# Financial keywords that suggest a table is a genuine financial statement
_FINANCIAL_KEYWORDS = {
    "total", "net", "income", "revenue", "assets", "liabilities",
    "equity", "cash", "flow", "earnings", "loss", "profit",
    "expense", "cost", "sales", "operating", "balance", "gross",
    "margin", "debt", "shares", "dividends", "interest", "tax",
    "depreciation", "amortization", "ebitda", "capital",
}

# Regex for a numeric value (possibly with $, commas, parentheses for negatives)
_NUMERIC_RE = re.compile(r"^[\$\(\-\s]*[\d,]+\.?\d*[\)\s]*$")

# Regex for suspicious non-ASCII / OCR artifact characters
_OCR_ARTIFACT_RE = re.compile(r"[^\x00-\x7F\u00A0-\u024F]")


def compute_confidence(table: LogicalTable) -> float:
    """
    Compute a composite confidence score for a logical table.

    The score is an equally-weighted average of five sub-scores:

    1. structural_integrity  – consistent column count across rows
    2. header_quality        – header row is non-empty and meaningful
    3. data_density          – fraction of non-empty cells
    4. numeric_consistency   – data rows contain reasonable numeric content
    5. keyword_presence      – financial keywords appear in the table
    6. ocr_cleanliness       – absence of OCR artifact characters

    Final score is clamped to [0.0, 1.0].
    """
    rows = table.rows
    if not rows:
        return 0.0

    scores = {
        "structural_integrity": _structural_integrity(rows),
        "header_quality": _header_quality(rows),
        "data_density": _data_density(rows),
        "numeric_consistency": _numeric_consistency(rows),
        "keyword_presence": _keyword_presence(rows),
        "ocr_cleanliness": _ocr_cleanliness(rows),
    }

    composite = sum(scores.values()) / len(scores)
    confidence = min(1.0, max(0.0, composite))

    logger.debug(
        "Confidence for table (page %d, file %s): %.3f — %s",
        table.start_page,
        table.source_file,
        confidence,
        scores,
    )
    return confidence


# ------------------------------------------------------------------
# Sub-score functions (each returns a float in [0.0, 1.0])
# ------------------------------------------------------------------


def _structural_integrity(rows: List[List[Optional[str]]]) -> float:
    """
    Score based on how consistent the column count is across rows.
    100 % same length → 1.0; high variance → low score.
    """
    if len(rows) < 2:
        return 0.5  # can't judge a single row

    lengths = [len(r) for r in rows]
    modal = max(set(lengths), key=lengths.count)
    matching = sum(1 for l in lengths if l == modal)
    return matching / len(lengths)


def _header_quality(rows: List[List[Optional[str]]]) -> float:
    """
    Score based on the quality of the header row (first row).
    """
    if not rows:
        return 0.0

    header = [str(c).strip() for c in rows[0] if c]
    if not header:
        return 0.0

    # Penalty if header cells are purely numeric (not a real header)
    numeric_header_cells = sum(1 for h in header if _NUMERIC_RE.match(h))
    numeric_ratio = numeric_header_cells / len(header)

    # Penalty if all cells are empty
    empty_ratio = 1 - (len(header) / max(len(rows[0]), 1))

    score = 1.0 - (numeric_ratio * 0.6) - (empty_ratio * 0.4)
    return max(0.0, score)


def _data_density(rows: List[List[Optional[str]]]) -> float:
    """
    Fraction of non-empty (non-None, non-whitespace) cells in the table.
    """
    total = 0
    filled = 0
    for row in rows:
        for cell in row:
            total += 1
            if cell and str(cell).strip():
                filled += 1
    if total == 0:
        return 0.0
    return filled / total


def _numeric_consistency(rows: List[List[Optional[str]]]) -> float:
    """
    For data rows (rows after the first), examine columns that appear to
    be numeric columns. Score = fraction of cells in those columns that
    are actually numeric.

    If no numeric column exists, return a neutral 0.5.
    """
    if len(rows) < 2:
        return 0.5

    data_rows = rows[1:]
    ncols = max(len(r) for r in data_rows) if data_rows else 0
    if ncols == 0:
        return 0.5

    # Identify columns with ≥ 30 % numeric content
    numeric_col_scores = []
    for col_idx in range(ncols):
        col_cells = [
            str(r[col_idx]).strip()
            for r in data_rows
            if col_idx < len(r) and r[col_idx]
        ]
        if not col_cells:
            continue
        numeric_count = sum(1 for c in col_cells if _NUMERIC_RE.match(c) or c in ("-", "—", "N/A", ""))
        ratio = numeric_count / len(col_cells)
        if ratio >= 0.30:
            numeric_col_scores.append(ratio)

    if not numeric_col_scores:
        return 0.5  # No numeric-looking columns found; neutral

    return sum(numeric_col_scores) / len(numeric_col_scores)


def _keyword_presence(rows: List[List[Optional[str]]]) -> float:
    """
    Score based on presence of financial keywords in the table.
    Finds up to 5 unique keywords; returns fraction found (max 1.0).
    """
    all_text = " ".join(
        str(cell).lower()
        for row in rows
        for cell in row
        if cell
    )
    found = {kw for kw in _FINANCIAL_KEYWORDS if kw in all_text}
    # Reward finding 3+ keywords with full score
    score = min(1.0, len(found) / 3.0)
    return score


def _ocr_cleanliness(rows: List[List[Optional[str]]]) -> float:
    """
    Penalise for OCR artifact characters (non-standard Unicode outside
    Latin Extended-B).
    """
    total_chars = 0
    artifact_chars = 0

    for row in rows:
        for cell in row:
            if not cell:
                continue
            text = str(cell)
            total_chars += len(text)
            artifact_chars += len(_OCR_ARTIFACT_RE.findall(text))

    if total_chars == 0:
        return 1.0

    artifact_ratio = artifact_chars / total_chars
    # Penalty curve: 5 % artifacts → score ≈ 0.5
    score = max(0.0, 1.0 - artifact_ratio * 20)
    return score
