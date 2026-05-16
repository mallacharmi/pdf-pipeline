"""
Unit tests for the TableReconstructor module.
Run with: python -m pytest tests/
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from src.extractor import RawPage, RawTable
from src.reconstructor import TableReconstructor


def make_page(page_num, tables):
    """Helper: create a RawPage with given raw tables."""
    return RawPage(page_number=page_num, text="", tables=tables)


def make_raw_table(page_num, rows):
    return RawTable(page_number=page_num, rows=rows)


class TestTableReconstructor:
    def setup_method(self):
        self.recon = TableReconstructor(source_file="test.pdf")

    def test_single_table_single_page(self):
        rows = [["Col A", "Col B"], ["1", "2"], ["3", "4"]]
        pages = [make_page(1, [make_raw_table(1, rows)])]
        result = self.recon.reconstruct(pages)
        assert len(result) == 1
        assert result[0].start_page == 1

    def test_empty_pages_returns_empty(self):
        pages = [make_page(1, []), make_page(2, [])]
        result = self.recon.reconstruct(pages)
        assert result == []

    def test_row_continuation_stitched(self):
        """Two tables on consecutive pages with identical headers → stitched into one."""
        header = ["Description", "Amount"]
        page1_table = make_raw_table(1, [header, ["Revenue", "1000"], ["Cost", "500"]])
        page2_table = make_raw_table(2, [header, ["Profit", "500"], ["Tax", "100"]])

        pages = [
            make_page(1, [page1_table]),
            make_page(2, [page2_table]),
        ]
        result = self.recon.reconstruct(pages)
        # Should be stitched into one logical table
        assert len(result) == 1
        # Should contain all data rows (header + 4 data rows)
        assert len(result[0].rows) >= 4

    def test_two_independent_tables_not_stitched(self):
        """Tables with completely different content should stay separate."""
        table1 = make_raw_table(1, [
            ["Risk Factor", "Details"],
            ["Market Risk", "High volatility in rates"],
            ["Credit Risk", "Counterparty defaults"],
        ])
        table2 = make_raw_table(3, [
            ["Quarter", "Q1", "Q2", "Q3"],
            ["Revenue", "100", "200", "300"],
        ])

        pages = [make_page(1, [table1]), make_page(3, [table2])]
        result = self.recon.reconstruct(pages)
        assert len(result) == 2

    def test_to_list_of_lists(self):
        rows = [["A", "B"], ["1", "2"]]
        pages = [make_page(1, [make_raw_table(1, rows)])]
        result = self.recon.reconstruct(pages)
        assert result[0].to_list_of_lists() == [["A", "B"], ["1", "2"]]

    def test_empty_rows_cleaned(self):
        rows = [["Col A", "Col B"], ["", ""], ["1", "2"], [None, None]]
        pages = [make_page(1, [make_raw_table(1, rows)])]
        result = self.recon.reconstruct(pages)
        assert len(result) == 1
        # Empty/None rows should be stripped
        for row in result[0].rows:
            assert any(c and c.strip() for c in row), f"All-empty row found: {row}"

    def test_headers_extracted(self):
        rows = [["Company", "Revenue", "Profit"], ["Apple", "100B", "25B"]]
        pages = [make_page(1, [make_raw_table(1, rows)])]
        result = self.recon.reconstruct(pages)
        assert "Company" in result[0].headers

    def test_multi_page_start_page_preserved(self):
        """Stitched table must retain the start_page of the first segment."""
        header = ["Item", "Value"]
        t1 = make_raw_table(5, [header, ["A", "1"]])
        t2 = make_raw_table(6, [header, ["B", "2"]])
        pages = [make_page(5, [t1]), make_page(6, [t2])]
        result = self.recon.reconstruct(pages)
        assert result[0].start_page == 5
