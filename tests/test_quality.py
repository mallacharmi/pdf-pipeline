"""
Unit tests for the quality (confidence score) module.
Run with: python -m pytest tests/
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from src.reconstructor import LogicalTable
from src.quality import compute_confidence


def make_table(rows, source_file="test.pdf", start_page=1):
    return LogicalTable(
        source_file=source_file,
        start_page=start_page,
        rows=rows,
    )


class TestComputeConfidence:
    def test_empty_table_returns_zero(self):
        tbl = make_table([])
        assert compute_confidence(tbl) == 0.0

    def test_score_in_range(self):
        rows = [
            ["Item", "2022", "2021"],
            ["Total Assets", "1000", "900"],
            ["Net Income", "200", "180"],
        ]
        score = compute_confidence(make_table(rows))
        assert 0.0 <= score <= 1.0

    def test_high_quality_financial_table(self):
        rows = [
            ["Description", "2023", "2022", "2021"],
            ["Total Revenue", "50,000", "45,000", "40,000"],
            ["Operating Income", "12,000", "10,000", "9,000"],
            ["Net Income", "8,000", "7,500", "6,500"],
            ["Total Assets", "200,000", "180,000", "160,000"],
            ["Total Liabilities", "120,000", "110,000", "100,000"],
            ["Cash Flow", "15,000", "14,000", "12,000"],
        ]
        score = compute_confidence(make_table(rows))
        assert score >= 0.5, f"Expected score >= 0.5 for clean table, got {score}"

    def test_low_quality_empty_cells(self):
        rows = [
            [None, None, None],
            [None, None, None],
            [None, None, None],
        ]
        score = compute_confidence(make_table(rows))
        assert score < 0.5

    def test_inconsistent_column_counts_lower_score(self):
        rows = [
            ["A", "B", "C"],
            ["x"],
            ["y", "z"],
            ["a", "b", "c", "d", "e"],
        ]
        score = compute_confidence(make_table(rows))
        # structural integrity should be low
        assert score < 0.8

    def test_score_is_float(self):
        rows = [["Col1", "Col2"], ["val1", "123"]]
        score = compute_confidence(make_table(rows))
        assert isinstance(score, float)


class TestStructuralIntegrity:
    def test_perfectly_aligned(self):
        from src.quality import _structural_integrity
        rows = [["A", "B"], ["C", "D"], ["E", "F"]]
        assert _structural_integrity(rows) == 1.0

    def test_misaligned(self):
        from src.quality import _structural_integrity
        rows = [["A", "B"], ["C"], ["D", "E", "F"]]
        score = _structural_integrity(rows)
        assert score < 1.0


class TestKeywordPresence:
    def test_financial_keywords_boost_score(self):
        from src.quality import _keyword_presence
        rows = [["Total Assets", "Net Income", "Revenue"]]
        score = _keyword_presence(rows)
        assert score == 1.0

    def test_no_keywords(self):
        from src.quality import _keyword_presence
        rows = [["foo", "bar", "baz"]]
        score = _keyword_presence(rows)
        assert score == 0.0
