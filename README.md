# PDF Data Extraction Pipeline for Financial Filings

A production-ready ETL pipeline that extracts structured data—tables, metadata, and footnotes—from SEC 10-K financial PDF filings and stores them in either **SQLite** or **Apache Parquet** format.

---

## Table of Contents

- [Overview](#overview)
- [Architecture](#architecture)
- [Project Structure](#project-structure)
- [Prerequisites](#prerequisites)
- [Setup & Installation](#setup--installation)
- [Running the Pipeline](#running-the-pipeline)
  - [With Docker (Recommended)](#with-docker-recommended)
  - [Without Docker (Local Python)](#without-docker-local-python)
- [CLI Reference](#cli-reference)
- [Output Format](#output-format)
  - [SQLite Output](#sqlite-output)
  - [Parquet Output](#parquet-output)
  - [Run Summary](#run-summary)
- [Confidence Score Heuristic](#confidence-score-heuristic)
- [Table Reconstruction Logic](#table-reconstruction-logic)
- [Running Tests](#running-tests)
- [Pipeline Limitations](#pipeline-limitations)

---

## Overview

This pipeline automates the extraction of financial data from PDF documents (SEC 10-K filings). It follows a classic **Extract → Transform → Load (ETL)** pattern:

1. **Extract** — Parse PDFs page-by-page using `pdfplumber`, capturing text, table coordinates, and layout geometry.
2. **Transform** — Reconstruct multi-page tables, normalise text, compute data quality scores, and extract cover-page metadata and footnotes.
3. **Load** — Persist structured data to either a portable SQLite database or analytics-optimised Parquet files.

---

## Architecture

```
input_data/
  └── company_10k.pdf
        │
        ▼
┌─────────────────────┐
│   PDF Extractor     │  (pdfplumber — pages, raw tables, text)
└────────┬────────────┘
         │  RawPage objects
         ▼
┌─────────────────────┐
│ Table Reconstructor │  (multi-page stitching, header detection)
└────────┬────────────┘
         │  LogicalTable objects
         ▼
┌─────────────────────┐
│  Quality Scorer     │  (confidence score 0.0–1.0)
└────────┬────────────┘
         │  Filtered + scored tables
         ▼
┌─────────────────────┐
│   Data Loader       │  (SQLite or Parquet)
└────────┬────────────┘
         │
         ▼
output_data/
  ├── output.db          (SQLite mode)
  ├── metadata.parquet   (Parquet mode)
  ├── financial_tables.parquet
  ├── footnotes.parquet
  └── run_summary.json
```

---

## Project Structure

```
pdf_pipeline/
├── Dockerfile
├── docker-compose.yml
├── .env.example
├── requirements.txt
├── main.py                   # CLI entry point
├── src/
│   ├── __init__.py
│   ├── pipeline.py           # Orchestrator (PDFExtractionPipeline)
│   ├── extractor.py          # PDF parsing (PDFExtractor)
│   ├── reconstructor.py      # Table stitching (TableReconstructor)
│   ├── quality.py            # Confidence scoring
│   └── loader.py             # SQLite & Parquet loaders
├── tests/
│   ├── __init__.py
│   ├── test_quality.py
│   ├── test_reconstructor.py
│   └── test_pipeline_integration.py
├── input_data/               # Place your PDFs here
└── output_data/              # Pipeline writes results here
```

---

## Prerequisites

- **Docker** ≥ 20.x and **Docker Compose** ≥ 1.29 (recommended)
- **OR** Python 3.10+ with pip

---

## Setup & Installation

### 1. Clone the repository

```bash
git clone <your-repo-url>
cd pdf_pipeline
```

### 2. Add your PDFs

Place one or more SEC 10-K PDF files in the `input_data/` directory:

```bash
cp /path/to/your_filing.pdf input_data/
```

You can download real 10-K filings from [SEC EDGAR](https://efts.sec.gov/LATEST/search-index?q=%2210-K%22&dateRange=custom&startdt=2023-01-01&enddt=2024-12-31&forms=10-K).

### 3. Configure environment variables (optional)

```bash
cp .env.example .env
# Edit .env as needed
```

---

## Running the Pipeline

### With Docker (Recommended)

**Build the image:**

```bash
docker-compose build
```

**Run with SQLite output:**

```bash
docker-compose run pdf-pipeline \
  --input-dir input_data \
  --output-format sqlite
```

**Run with Parquet output and a confidence threshold:**

```bash
docker-compose run pdf-pipeline \
  --input-dir input_data \
  --output-format parquet \
  --confidence-threshold 0.5
```

**View help:**

```bash
docker-compose run pdf-pipeline --help
```

Results appear in the `output_data/` directory on your host machine.

---

### Without Docker (Local Python)

```bash
# Create and activate a virtual environment
python3 -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Run the pipeline
python main.py --input-dir input_data --output-format sqlite
python main.py --input-dir input_data --output-format parquet --confidence-threshold 0.4
```

---

## CLI Reference

| Argument | Required | Default | Description |
|---|---|---|---|
| `--input-dir` | ✅ | — | Path to directory containing PDF files |
| `--output-format` | ✅ | — | `sqlite` or `parquet` |
| `--confidence-threshold` | ❌ | `0.0` | Float in [0.0, 1.0]. Tables below this score are excluded |
| `--output-dir` | ❌ | `output_data` | Directory for output files |
| `--log-level` | ❌ | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |

---

## Output Format

### SQLite Output

File: `output_data/output.db`

**`metadata` table**

| Column | Type | Description |
|---|---|---|
| `source_file` | TEXT NOT NULL | PDF filename |
| `company_name` | TEXT | Extracted company name |
| `cik` | TEXT | SEC Central Index Key |
| `fiscal_year_end` | TEXT | e.g. "December 31, 2023" |
| `extraction_timestamp` | TEXT NOT NULL | ISO 8601 UTC timestamp |

**`financial_tables` table**

| Column | Type | Description |
|---|---|---|
| `table_id` | INTEGER PK AUTOINCREMENT | Unique row ID |
| `source_file` | TEXT NOT NULL | PDF filename |
| `page_number` | INTEGER NOT NULL | Starting page of the table |
| `table_json` | TEXT NOT NULL | JSON-encoded list-of-lists |
| `confidence_score` | REAL NOT NULL | Quality score in [0.0, 1.0] |

**`footnotes` table**

| Column | Type | Description |
|---|---|---|
| `footnote_id` | INTEGER PK AUTOINCREMENT | Unique row ID |
| `source_file` | TEXT NOT NULL | PDF filename |
| `page_number` | INTEGER NOT NULL | Page where footnote appears |
| `footnote_text` | TEXT NOT NULL | Extracted footnote content |

**Example query:**

```sql
sqlite3 output_data/output.db
SELECT source_file, company_name, fiscal_year_end FROM metadata;
SELECT page_number, confidence_score FROM financial_tables WHERE confidence_score >= 0.7;
```

---

### Parquet Output

Files in `output_data/`:

- `metadata.parquet`
- `financial_tables.parquet`
- `footnotes.parquet`

Schemas mirror the SQLite tables above (excluding auto-increment IDs).

**Read with Python:**

```python
import pandas as pd
df = pd.read_parquet("output_data/financial_tables.parquet")
print(df.head())
```

---

### Run Summary

File: `output_data/run_summary.json`

```json
{
  "total_files_processed": 3,
  "files_with_errors": [],
  "total_tables_extracted": 47,
  "tables_below_threshold": 5,
  "average_confidence_score": 0.723,
  "run_timestamp": "2024-01-15T10:30:00+00:00"
}
```

---

## Confidence Score Heuristic

Each extracted table receives a composite confidence score computed as the unweighted average of six sub-scores:

| Sub-score | What it measures |
|---|---|
| **Structural Integrity** | Fraction of rows with the modal column count (penalises jagged tables) |
| **Header Quality** | Non-numeric, non-empty header row (numeric-only headers suggest a mis-parsed table) |
| **Data Density** | Fraction of non-empty cells (sparse tables score lower) |
| **Numeric Consistency** | Fraction of data cells in numeric columns that are actually numeric |
| **Keyword Presence** | Presence of financial terms ("total", "net income", "assets", etc.) |
| **OCR Cleanliness** | Absence of non-standard Unicode characters (OCR artefacts) |

All sub-scores are in [0.0, 1.0]. The final score is clamped to [0.0, 1.0].

---

## Table Reconstruction Logic

Financial 10-K tables commonly span multiple pages. The `TableReconstructor` detects and stitches continuations using two strategies:

1. **Row-continuation**: When the next page's table has an identical header row, it is treated as a continuation. The repeated header is dropped, and data rows are appended.

2. **Column-split**: When consecutive tables share ≥ 40 % of their first-column values (Jaccard similarity), extra columns from the second table are merged into matching rows of the first.

Stitching is limited to tables within 2 pages of each other to avoid false positives.

---

## Running Tests

**With Docker:**

```bash
docker-compose run pdf-pipeline python -m pytest tests/ -v
```

**Locally:**

```bash
pip install pytest
python -m pytest tests/ -v
```

The integration tests require `reportlab` to synthesise test PDFs:

```bash
pip install reportlab
python -m pytest tests/test_pipeline_integration.py -v
```

---

### Pipeline Limitations

This pipeline handles a broad range of standard 10-K filings, but several document types and layouts will degrade extraction quality or cause failures:

**1. Image-based and scanned PDFs.** PDFs that were produced by scanning physical pages contain no machine-readable text layer. `pdfplumber` cannot extract any text or table structure from these files. While some pipelines incorporate an OCR step (e.g., Tesseract), this pipeline does not include one. Such files will produce empty or near-empty results with very low confidence scores. Workaround: pre-process scanned PDFs through an external OCR tool before feeding them into this pipeline.

**2. Complex multi-column page layouts.** Many 10-K cover pages and narrative sections use two- or three-column text layouts for readability. Standard PDF text-extraction reads characters in geometric order (left-to-right, top-to-bottom) without understanding column boundaries, which causes text from different columns to be interleaved. This makes metadata extraction from such pages unreliable and can corrupt footnote text.

**3. Tables rendered as images.** Some publishers embed financial tables as rasterised PNG or JPEG images within the PDF rather than as typeset text. These are invisible to `pdfplumber` and will be silently skipped. The pipeline provides no mechanism to detect or flag image-based tables.

**4. Deeply nested or hierarchical headers.** Standard 10-K tables sometimes feature three or more levels of column headers (e.g., a top-level span "Fiscal Year", a mid-level "Quarter", and leaf columns "Q1 2023", "Q2 2023"). The current reconstructor flattens only the first header row. Deeply nested headers will be partially collapsed, potentially producing misleading column names in the `table_json` output.

**5. Tables with no visible grid lines.** The primary table detection strategy relies on the presence of ruled lines (rectangles) in the PDF. Some financial tables use only whitespace and indentation for alignment ("whitespace-separated" tables). Detection accuracy for such tables is lower, and the extracted row/column boundaries may be incorrect.

**6. Very large PDFs (hundreds of pages).** Memory usage scales roughly linearly with the number of pages loaded simultaneously. Processing a 500-page 10-K may require several gigabytes of RAM. For production workloads, consider adding page-range batching or streaming processing.

**7. Non-standard document structures.** This pipeline's metadata extraction is tuned for the standard SEC 10-K cover page format. Foreign filers (Form 20-F), amended filings (10-K/A), or documents with unusual cover layouts may result in missing or incorrect `company_name`, `cik`, or `fiscal_year_end` values.

**8. Poor-quality OCR from third-party PDFs.** Even "digital" PDFs that passed through low-quality OCR will contain substitution errors (e.g., `O` for `0`, `l` for `1`). The OCR cleanliness sub-score penalises non-ASCII artefacts, but single-character substitutions within ASCII are undetectable without domain-specific validation rules.
