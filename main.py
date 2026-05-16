"""
PDF Data Extraction Pipeline for Financial Filings
Entry point and CLI orchestrator.
"""

import argparse
import logging
import os
import sys

from src.pipeline import PDFExtractionPipeline


def setup_logging(log_level: str = "INFO") -> None:
    """Configure logging for the application."""
    numeric_level = getattr(logging, log_level.upper(), None)
    if not isinstance(numeric_level, int):
        numeric_level = logging.INFO

    logging.basicConfig(
        level=numeric_level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[logging.StreamHandler(sys.stdout)],
    )


def parse_args() -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description=(
            "PDF Data Extraction Pipeline for Financial Filings.\n"
            "Extracts tables, metadata, and footnotes from SEC 10-K filings "
            "and stores them in SQLite or Parquet format."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python main.py --input-dir input_data --output-format sqlite\n"
            "  python main.py --input-dir input_data --output-format parquet --confidence-threshold 0.5\n"
            "  python main.py --input-dir ./pdfs --output-format sqlite --output-dir ./results\n"
        ),
    )

    parser.add_argument(
        "--input-dir",
        required=True,
        help="Directory containing input PDF files to process.",
    )
    parser.add_argument(
        "--output-format",
        choices=["sqlite", "parquet"],
        required=True,
        help="Desired output format: 'sqlite' for a SQLite database, 'parquet' for Apache Parquet files.",
    )
    parser.add_argument(
        "--confidence-threshold",
        type=float,
        default=0.0,
        help=(
            "Minimum confidence score (0.0 to 1.0) for tables to be included in output. "
            "Tables with a score below this threshold will be excluded. Default: 0.0"
        ),
    )
    parser.add_argument(
        "--output-dir",
        default="output_data",
        help="Directory where output files will be written. Default: output_data",
    )
    parser.add_argument(
        "--log-level",
        default=os.environ.get("LOG_LEVEL", "INFO"),
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging verbosity level. Default: INFO",
    )

    return parser.parse_args()


def main() -> None:
    """Main entry point for the PDF extraction pipeline."""
    args = parse_args()
    setup_logging(args.log_level)
    logger = logging.getLogger(__name__)

    logger.info("=" * 60)
    logger.info("PDF Data Extraction Pipeline — Starting")
    logger.info("=" * 60)
    logger.info("Input Directory:      %s", args.input_dir)
    logger.info("Output Format:        %s", args.output_format)
    logger.info("Output Directory:     %s", args.output_dir)
    logger.info("Confidence Threshold: %.2f", args.confidence_threshold)
    logger.info("=" * 60)

    # Validate input directory
    if not os.path.isdir(args.input_dir):
        logger.error("Input directory does not exist or is not a directory: %s", args.input_dir)
        sys.exit(1)

    # Validate confidence threshold range
    if not (0.0 <= args.confidence_threshold <= 1.0):
        logger.error(
            "Confidence threshold must be between 0.0 and 1.0, got: %.4f",
            args.confidence_threshold,
        )
        sys.exit(1)

    # Create output directory if it doesn't exist
    os.makedirs(args.output_dir, exist_ok=True)

    # Run the pipeline
    pipeline = PDFExtractionPipeline(
        input_dir=args.input_dir,
        output_dir=args.output_dir,
        output_format=args.output_format,
        confidence_threshold=args.confidence_threshold,
    )
    pipeline.run()

    logger.info("Pipeline completed. Results written to: %s", args.output_dir)


if __name__ == "__main__":
    main()
