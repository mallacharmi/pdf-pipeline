"""
Data Loader Module
Handles saving extracted data to SQLite or Apache Parquet format.
"""

import json
import logging
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List

import pandas as pd

logger = logging.getLogger(__name__)


# ------------------------------------------------------------------
# SQLite Loader
# ------------------------------------------------------------------


class SQLiteLoader:
    """
    Loads extracted financial data into a SQLite database file.
    """

    DB_FILENAME = "output.db"

    def __init__(self, output_dir: str) -> None:
        self.db_path = os.path.join(output_dir, self.DB_FILENAME)

    def initialize(self) -> None:
        """Create the database and all required tables."""
        with self._connect() as conn:
            self._create_schema(conn)
        logger.info("SQLite database initialised at: %s", self.db_path)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    @staticmethod
    def _create_schema(conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS metadata (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                source_file         TEXT    NOT NULL,
                company_name        TEXT,
                cik                 TEXT,
                fiscal_year_end     TEXT,
                extraction_timestamp TEXT   NOT NULL
            );

            CREATE TABLE IF NOT EXISTS financial_tables (
                table_id            INTEGER PRIMARY KEY AUTOINCREMENT,
                source_file         TEXT    NOT NULL,
                page_number         INTEGER NOT NULL,
                table_json          TEXT    NOT NULL,
                confidence_score    REAL    NOT NULL
            );

            CREATE TABLE IF NOT EXISTS footnotes (
                footnote_id         INTEGER PRIMARY KEY AUTOINCREMENT,
                source_file         TEXT    NOT NULL,
                page_number         INTEGER NOT NULL,
                footnote_text       TEXT    NOT NULL
            );
            """
        )
        conn.commit()

    # ------------------------------------------------------------------
    # Insert methods
    # ------------------------------------------------------------------

    def insert_metadata(self, records: List[Dict[str, Any]]) -> None:
        if not records:
            return
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO metadata
                    (source_file, company_name, cik, fiscal_year_end, extraction_timestamp)
                VALUES
                    (:source_file, :company_name, :cik, :fiscal_year_end, :extraction_timestamp)
                """,
                records,
            )
            conn.commit()
        logger.debug("Inserted %d metadata record(s)", len(records))

    def insert_tables(self, records: List[Dict[str, Any]]) -> None:
        if not records:
            return
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO financial_tables
                    (source_file, page_number, table_json, confidence_score)
                VALUES
                    (:source_file, :page_number, :table_json, :confidence_score)
                """,
                records,
            )
            conn.commit()
        logger.debug("Inserted %d financial table record(s)", len(records))

    def insert_footnotes(self, records: List[Dict[str, Any]]) -> None:
        if not records:
            return
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO footnotes
                    (source_file, page_number, footnote_text)
                VALUES
                    (:source_file, :page_number, :footnote_text)
                """,
                records,
            )
            conn.commit()
        logger.debug("Inserted %d footnote record(s)", len(records))


# ------------------------------------------------------------------
# Parquet Loader
# ------------------------------------------------------------------


class ParquetLoader:
    """
    Loads extracted financial data into Apache Parquet files.
    """

    def __init__(self, output_dir: str) -> None:
        self.output_dir = output_dir
        self._metadata_rows: List[Dict[str, Any]] = []
        self._table_rows: List[Dict[str, Any]] = []
        self._footnote_rows: List[Dict[str, Any]] = []

    def buffer_metadata(self, records: List[Dict[str, Any]]) -> None:
        self._metadata_rows.extend(records)

    def buffer_tables(self, records: List[Dict[str, Any]]) -> None:
        self._table_rows.extend(records)

    def buffer_footnotes(self, records: List[Dict[str, Any]]) -> None:
        self._footnote_rows.extend(records)

    def flush(self) -> None:
        """Write all buffered data to Parquet files."""
        self._write_parquet(
            self._metadata_rows,
            "metadata.parquet",
            columns=["source_file", "company_name", "cik", "fiscal_year_end", "extraction_timestamp"],
        )
        self._write_parquet(
            self._table_rows,
            "financial_tables.parquet",
            columns=["source_file", "page_number", "table_json", "confidence_score"],
        )
        self._write_parquet(
            self._footnote_rows,
            "footnotes.parquet",
            columns=["source_file", "page_number", "footnote_text"],
        )

    def _write_parquet(
        self,
        records: List[Dict[str, Any]],
        filename: str,
        columns: List[str],
    ) -> None:
        path = os.path.join(self.output_dir, filename)

        if records:
            df = pd.DataFrame(records, columns=columns)
        else:
            # Write an empty Parquet with the correct schema
            df = pd.DataFrame(columns=columns)

        df.to_parquet(path, index=False, engine="pyarrow")
        logger.info("Wrote %d row(s) to %s", len(df), path)


# ------------------------------------------------------------------
# Shared helpers
# ------------------------------------------------------------------


def table_to_json(rows: List[List[Any]]) -> str:
    """Serialize a table (list-of-lists) to a compact JSON string."""
    return json.dumps(rows, ensure_ascii=False, separators=(",", ":"))


def utc_now_iso() -> str:
    """Return current UTC time as an ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat()
