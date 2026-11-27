#!/usr/bin/env python3
"""
SHC Platform — Patient Data Ingestion Pipeline
===============================================
Entry-point that wires together:
  1. Extraction & normalisation  (etl.extractor)
  2. API loading with fault tolerance (etl.loader)

Usage
-----
Run directly:
    python main.py

Via environment variables (all optional — sane defaults provided):
    CSV_PATH              Path to the input CSV file     (default: data/patients.csv)
    API_URL               SHC API endpoint               (default: https://api.mock-shc.com/v1/patients)
    API_TOKEN             Bearer token                   (default: "")
    BATCH_SIZE            Records per API request        (default: 100)
    MAX_RPS               Max requests per second        (default: 5)
    MAX_RETRIES           Retry attempts on 429/5xx      (default: 5)
    BASE_BACKOFF_S        Initial backoff in seconds     (default: 1.0)
    MAX_BACKOFF_S         Maximum backoff cap            (default: 60.0)
    FAILED_RECORDS_PATH   Path for failed records log    (default: output/failed_records.json)
    LOG_LEVEL             Logging verbosity              (default: INFO)
    LOG_FILE              Optional log file path         (default: "")
    DRY_RUN               Set to "1" to skip API calls   (default: "0")
"""

import json
import os
import sys
from pathlib import Path

from etl.extractor import extract
from etl.logger import get_logger

logger = get_logger("shc_pipeline.main")

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

CSV_PATH = Path(os.getenv("CSV_PATH", "data/patients.csv"))
DRY_RUN  = os.getenv("DRY_RUN", "0").strip().lower() in ("1", "true", "yes")


def run_pipeline() -> int:
    """
    Executes the full ETL pipeline.

    Returns
    -------
    int
        Exit code — 0 on success, 1 if any records failed to load.
    """
    logger.info("Pipeline starting", extra={"csv_path": str(CSV_PATH), "dry_run": DRY_RUN})

    # ── Step 1: Extract & Normalise ────────────────────────────────────────
    if not CSV_PATH.exists():
        logger.error("Input CSV not found", extra={"path": str(CSV_PATH)})
        return 1

    try:
        records = extract(CSV_PATH)
    except Exception as exc:
        logger.error("Extraction failed", extra={"error": str(exc)})
        return 1

    logger.info("Extraction complete", extra={"records": len(records)})

    # Pretty-print the normalised records to stdout (useful for debugging)
    if os.getenv("LOG_LEVEL", "INFO").upper() == "DEBUG":
        print(json.dumps(records, indent=2, default=str))

    # ── Step 2: Load into API ──────────────────────────────────────────────
    if DRY_RUN:
        logger.info(
            "DRY_RUN=1 — skipping API calls; normalised records shown above",
            extra={"records_count": len(records)},
        )
        # Print normalised records so they can be inspected
        print(json.dumps(records, indent=2, default=str))
        return 0

    # Lazy import so a DRY_RUN never touches the loader (useful in CI)
    from etl.loader import load  # noqa: PLC0415

    result = load(records)

    exit_code = 0 if result["failed"] == 0 else 1
    logger.info(
        "Pipeline finished",
        extra={
            "success": result["success"],
            "failed": result["failed"],
            "exit_code": exit_code,
        },
    )
    return exit_code


if __name__ == "__main__":
    sys.exit(run_pipeline())
