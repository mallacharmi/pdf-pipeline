"""
Integration tests: create a minimal synthetic PDF, run the pipeline, verify outputs.
Run with: python -m pytest tests/
Requires pdfplumber and its dependencies to be installed.
"""

import json
import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

# ---------------------------------------------------------------------------
# Helpers to create a synthetic PDF using reportlab (optional dependency)
# If reportlab is not installed, skip the integration test.
# ---------------------------------------------------------------------------

try:
    from reportlab.lib.pagesizes import letter
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet

    REPORTLAB_AVAILABLE = True
except ImportError:
    REPORTLAB_AVAILABLE = False


def create_synthetic_pdf(path: str) -> None:
    """Create a minimal 10-K–like PDF with a cover page and two tables."""
    doc = SimpleDocTemplate(path, pagesize=letter)
    styles = getSampleStyleSheet()
    story = []

    # Cover page metadata
    story.append(Paragraph("ACME CORPORATION", styles["Title"]))
    story.append(Paragraph("Annual Report on Form 10-K", styles["Heading1"]))
    story.append(Paragraph("CIK: 0001234567", styles["Normal"]))
    story.append(Paragraph("Fiscal Year Ended December 31, 2023", styles["Normal"]))
    story.append(Spacer(1, 30))

    # Financial table 1: Income Statement
    data1 = [
        ["Description", "2023", "2022", "2021"],
        ["Total Revenue", "50,000", "45,000", "40,000"],
        ["Operating Income", "12,000", "10,000", "9,000"],
        ["Net Income", "8,000", "7,500", "6,500"],
        ["Total Assets", "200,000", "180,000", "160,000"],
        ["Total Liabilities", "120,000", "110,000", "100,000"],
    ]
    t1 = Table(data1, hAlign="LEFT")
    t1.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightblue),
    ]))
    story.append(Paragraph("Consolidated Income Statement", styles["Heading2"]))
    story.append(t1)
    story.append(Spacer(1, 20))

    # Financial table 2: Balance Sheet
    data2 = [
        ["Item", "Amount"],
        ["Cash", "10,000"],
        ["Receivables", "25,000"],
        ["Inventory", "15,000"],
    ]
    t2 = Table(data2, hAlign="LEFT")
    t2.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgreen),
    ]))
    story.append(Paragraph("Balance Sheet Excerpt", styles["Heading2"]))
    story.append(t2)

    # Footnote-like text
    story.append(Spacer(1, 30))
    story.append(Paragraph(
        "(1) All figures are in thousands of USD unless otherwise stated.",
        styles["Normal"],
    ))

    doc.build(story)


@pytest.mark.skipif(not REPORTLAB_AVAILABLE, reason="reportlab not installed")
class TestPipelineIntegration:

    def setup_method(self):
        self.tmp_dir = tempfile.mkdtemp()
        self.input_dir = os.path.join(self.tmp_dir, "input")
        self.output_dir = os.path.join(self.tmp_dir, "output")
        os.makedirs(self.input_dir)
        os.makedirs(self.output_dir)

        self.pdf_path = os.path.join(self.input_dir, "acme_10k.pdf")
        create_synthetic_pdf(self.pdf_path)

    # ----------------------------------------------------------------
    # SQLite output tests
    # ----------------------------------------------------------------

    def _run_sqlite(self, threshold=0.0):
        from src.pipeline import PDFExtractionPipeline
        pipeline = PDFExtractionPipeline(
            input_dir=self.input_dir,
            output_dir=self.output_dir,
            output_format="sqlite",
            confidence_threshold=threshold,
        )
        pipeline.run()

    def test_sqlite_db_created(self):
        self._run_sqlite()
        db_path = os.path.join(self.output_dir, "output.db")
        assert os.path.exists(db_path), "output.db not created"

    def test_sqlite_schema_correct(self):
        self._run_sqlite()
        db_path = os.path.join(self.output_dir, "output.db")
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # Check tables exist
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {row[0] for row in cursor.fetchall()}
        assert "metadata" in tables
        assert "financial_tables" in tables
        assert "footnotes" in tables
        conn.close()

    def test_sqlite_metadata_populated(self):
        self._run_sqlite()
        conn = sqlite3.connect(os.path.join(self.output_dir, "output.db"))
        rows = conn.execute("SELECT * FROM metadata").fetchall()
        conn.close()
        assert len(rows) >= 1, "No metadata rows found"
        # source_file should be the PDF filename
        assert "acme_10k.pdf" in rows[0][1]

    def test_sqlite_tables_have_valid_json(self):
        self._run_sqlite()
        conn = sqlite3.connect(os.path.join(self.output_dir, "output.db"))
        rows = conn.execute("SELECT table_json, confidence_score FROM financial_tables").fetchall()
        conn.close()
        for table_json, score in rows:
            parsed = json.loads(table_json)
            assert isinstance(parsed, list)
            assert 0.0 <= score <= 1.0

    def test_sqlite_confidence_scores_not_null(self):
        self._run_sqlite()
        conn = sqlite3.connect(os.path.join(self.output_dir, "output.db"))
        null_count = conn.execute(
            "SELECT COUNT(*) FROM financial_tables WHERE confidence_score IS NULL"
        ).fetchone()[0]
        conn.close()
        assert null_count == 0

    def test_sqlite_threshold_filtering(self):
        self._run_sqlite(threshold=0.0)
        conn = sqlite3.connect(os.path.join(self.output_dir, "output.db"))
        count_all = conn.execute("SELECT COUNT(*) FROM financial_tables").fetchone()[0]
        conn.close()

        # Re-run with very high threshold; should keep fewer or equal tables
        import shutil
        shutil.rmtree(self.output_dir)
        os.makedirs(self.output_dir)
        self._run_sqlite(threshold=0.99)
        conn = sqlite3.connect(os.path.join(self.output_dir, "output.db"))
        count_high = conn.execute("SELECT COUNT(*) FROM financial_tables").fetchone()[0]
        conn.close()
        assert count_high <= count_all

    # ----------------------------------------------------------------
    # Parquet output tests
    # ----------------------------------------------------------------

    def _run_parquet(self):
        from src.pipeline import PDFExtractionPipeline
        pipeline = PDFExtractionPipeline(
            input_dir=self.input_dir,
            output_dir=self.output_dir,
            output_format="parquet",
            confidence_threshold=0.0,
        )
        pipeline.run()

    def test_parquet_files_created(self):
        self._run_parquet()
        for fname in ["metadata.parquet", "financial_tables.parquet", "footnotes.parquet"]:
            assert os.path.exists(os.path.join(self.output_dir, fname)), f"{fname} not created"

    def test_parquet_schemas(self):
        import pandas as pd
        self._run_parquet()

        meta = pd.read_parquet(os.path.join(self.output_dir, "metadata.parquet"))
        assert "source_file" in meta.columns
        assert "extraction_timestamp" in meta.columns

        tables = pd.read_parquet(os.path.join(self.output_dir, "financial_tables.parquet"))
        assert "table_json" in tables.columns
        assert "confidence_score" in tables.columns

        footnotes = pd.read_parquet(os.path.join(self.output_dir, "footnotes.parquet"))
        assert "footnote_text" in footnotes.columns

    # ----------------------------------------------------------------
    # Summary report tests
    # ----------------------------------------------------------------

    def test_run_summary_created(self):
        self._run_sqlite()
        summary_path = os.path.join(self.output_dir, "run_summary.json")
        assert os.path.exists(summary_path)

    def test_run_summary_schema(self):
        self._run_sqlite()
        with open(os.path.join(self.output_dir, "run_summary.json")) as f:
            summary = json.load(f)

        required_keys = [
            "total_files_processed",
            "files_with_errors",
            "total_tables_extracted",
            "tables_below_threshold",
            "average_confidence_score",
            "run_timestamp",
        ]
        for key in required_keys:
            assert key in summary, f"Missing key: {key}"

        assert isinstance(summary["total_files_processed"], int)
        assert isinstance(summary["files_with_errors"], list)
        assert isinstance(summary["total_tables_extracted"], int)
        assert isinstance(summary["tables_below_threshold"], int)
        assert isinstance(summary["average_confidence_score"], float)
        assert isinstance(summary["run_timestamp"], str)
