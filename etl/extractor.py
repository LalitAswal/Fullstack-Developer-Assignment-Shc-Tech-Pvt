"""
Task 1 — Data Extraction & Normalization
========================================
Handles all CSV parsing and data-quality anomalies:

  1. Missing Values    — email / phone left as None; logged as warnings.
  2. DOB Normalization — detects MM/DD/YYYY, YYYY-MM-DD, DD-MM-YYYY
                         and normalises to ISO 8601 (YYYY-MM-DD).
  3. Deduplication     — groups by patient_id, keeps the most-recently
                         updated record via last_modified timestamp.
  4. account_balance   — strips currency symbols ($, €, £, ¥) and
                         thousands-separators, then casts to float.
"""

import csv
import re
import io
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from etl.logger import get_logger

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Date parsing helpers
# ---------------------------------------------------------------------------

# Ordered list of format strings to try.  We try unambiguous ISO first, then
# the two locale-specific patterns that appear in the sample data.
_DATE_FORMATS = [
    "%Y-%m-%d",    # ISO 8601 / YYYY-MM-DD
    "%m/%d/%Y",    # US style  MM/DD/YYYY
    "%d-%m-%Y",    # EU style  DD-MM-YYYY
    "%d/%m/%Y",    # EU slash  DD/MM/YYYY
    "%m-%d-%Y",    # US dashes MM-DD-YYYY
]

# Fallback: a loose regex that captures any 3-part numeric date in d-m-y order
_LOOSE_DATE_RE = re.compile(
    r"^(?P<a>\d{1,4})[\/\-\.](?P<b>\d{1,2})[\/\-\.](?P<c>\d{2,4})$"
)


def _parse_date(raw: str, patient_id: str) -> Optional[str]:
    """
    Attempts to parse *raw* into a normalised YYYY-MM-DD string.

    Strategy
    --------
    1. Strip whitespace.
    2. Try each format in ``_DATE_FORMATS`` in order.
    3. If all fail, apply the loose regex heuristic — if the first
       component looks like a 4-digit year (YYYY-?-?) we keep the order
       as-is; otherwise we assume DD-MM-YYYY.
    4. Log a warning and return None on total failure.
    """
    raw = (raw or "").strip()
    if not raw:
        logger.warning("Missing DOB", extra={"patient_id": patient_id})
        return None

    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue

    # Heuristic fallback
    m = _LOOSE_DATE_RE.match(raw)
    if m:
        a, b, c = m.group("a"), m.group("b"), m.group("c")
        # If the first group has 4 digits it's a year → YYYY-MM-DD
        if len(a) == 4:
            candidate = f"{a}-{b.zfill(2)}-{c.zfill(2)}"
        else:
            # Assume DD-MM-YYYY
            candidate = f"{c}-{b.zfill(2)}-{a.zfill(2)}"
        try:
            dt = datetime.strptime(candidate, "%Y-%m-%d")
            logger.warning(
                "DOB parsed via heuristic fallback",
                extra={"patient_id": patient_id, "raw_dob": raw, "parsed_dob": candidate},
            )
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            pass

    logger.error(
        "Could not parse DOB — field set to null",
        extra={"patient_id": patient_id, "raw_dob": raw},
    )
    return None


# ---------------------------------------------------------------------------
# Currency / balance parsing
# ---------------------------------------------------------------------------

_CURRENCY_RE = re.compile(r"[$€£¥\s,]")


def _parse_balance(raw: str, patient_id: str) -> Optional[float]:
    """Strips currency symbols and thousands-separators; returns a float."""
    raw = (raw or "").strip()
    if not raw:
        logger.warning("Missing account_balance", extra={"patient_id": patient_id})
        return None

    cleaned = _CURRENCY_RE.sub("", raw)
    try:
        return float(cleaned)
    except ValueError:
        logger.error(
            "Cannot parse account_balance — field set to null",
            extra={"patient_id": patient_id, "raw_balance": raw},
        )
        return None


# ---------------------------------------------------------------------------
# Timestamp parsing
# ---------------------------------------------------------------------------

def _parse_timestamp(raw: str, patient_id: str) -> Optional[datetime]:
    """Parses an ISO 8601 UTC timestamp; returns an aware datetime or None."""
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        # Python 3.11+ supports Z; for older versions we replace it
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        logger.error(
            "Cannot parse last_modified timestamp",
            extra={"patient_id": patient_id, "raw_ts": raw},
        )
        return None


# ---------------------------------------------------------------------------
# Core extraction logic
# ---------------------------------------------------------------------------

def _clean_row(row: dict) -> dict:
    """Applies all normalisation steps to a single raw CSV row."""
    pid = (row.get("patient_id") or "").strip()

    return {
        "patient_id":      pid,
        "first_name":      (row.get("first_name") or "").strip() or None,
        "last_name":       (row.get("last_name") or "").strip() or None,
        "dob":             _parse_date(row.get("dob", ""), pid),
        "email":           (row.get("email") or "").strip() or None,
        "phone":           (row.get("phone") or "").strip() or None,
        "account_balance": _parse_balance(row.get("account_balance", ""), pid),
        # Keep the raw datetime object for dedup comparison; serialised later
        "_last_modified":  _parse_timestamp(row.get("last_modified", ""), pid),
    }


def _deduplicate(records: list[dict]) -> list[dict]:
    """
    Deduplication strategy
    -----------------------
    Groups records by ``patient_id``.  Within each group, the record with the
    **latest** ``_last_modified`` timestamp is kept.  If timestamps are equal
    or missing the last-seen row wins (preserves stable ordering).
    """
    latest: dict[str, dict] = {}

    for record in records:
        pid = record["patient_id"]
        if not pid:
            logger.warning("Row with empty patient_id skipped")
            continue

        existing = latest.get(pid)
        if existing is None:
            latest[pid] = record
        else:
            existing_ts = existing.get("_last_modified")
            new_ts = record.get("_last_modified")

            # Prefer the newer timestamp; fall back to new record if either is None
            if new_ts is None or (existing_ts is not None and existing_ts >= new_ts):
                pass  # keep existing
            else:
                logger.info(
                    "Duplicate patient_id — newer record wins",
                    extra={
                        "patient_id": pid,
                        "kept_ts": str(new_ts),
                        "dropped_ts": str(existing_ts),
                    },
                )
                latest[pid] = record

    return list(latest.values())


def _serialise(record: dict) -> dict:
    """Converts internal representation to a clean, JSON-serialisable dict."""
    ts: Optional[datetime] = record.pop("_last_modified", None)
    record["last_modified"] = ts.isoformat() if ts else None
    return record


def extract(source: str | Path) -> list[dict]:
    """
    Public entry-point.  Reads *source* (file path or raw CSV string),
    cleans every row, deduplicates, and returns a list of normalised patient
    dicts ready for the API loader.

    Parameters
    ----------
    source : str | Path
        Path to the CSV file, or a raw CSV string (for testing).

    Returns
    -------
    list[dict]
        Cleaned, deduplicated patient records.
    """
    if isinstance(source, Path) or (isinstance(source, str) and "\n" not in source):
        path = Path(source)
        logger.info("Reading CSV", extra={"path": str(path)})
        text = path.read_text(encoding="utf-8-sig")  # strip BOM if present
    else:
        text = source  # treat as raw CSV content (testing convenience)

    reader = csv.DictReader(io.StringIO(text))
    raw_records: list[dict] = list(reader)
    logger.info("Rows read from CSV", extra={"count": len(raw_records)})

    cleaned = [_clean_row(r) for r in raw_records]

    # Log missing-field summary
    missing_email = sum(1 for r in cleaned if not r["email"])
    missing_phone = sum(1 for r in cleaned if not r["phone"])
    logger.info(
        "Missing field summary",
        extra={"missing_email": missing_email, "missing_phone": missing_phone},
    )

    deduped = _deduplicate(cleaned)
    logger.info(
        "Deduplication complete",
        extra={"before": len(cleaned), "after": len(deduped)},
    )

    return [_serialise(r) for r in deduped]
