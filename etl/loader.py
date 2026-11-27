"""
Task 2 — API Integration & Fault Tolerance
==========================================
Ingests normalised patient records into the SHC Platform API.

Features
--------
* Batching        — splits records into chunks of ≤ BATCH_SIZE (default 100).
* Rate limiting   — token-bucket implementation; honours MAX_RPS (default 5).
* Retry / backoff — exponential backoff on 429 and 5xx responses with jitter.
* Error logging   — 400 responses are captured and written to FAILED_RECORDS_PATH
                    without halting the pipeline.
"""

import asyncio
import json
import math
import os
import random
import time
from pathlib import Path
from typing import Any

import httpx

from etl.logger import get_logger

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Configuration (all overridable via environment variables)
# ---------------------------------------------------------------------------

API_URL          = os.getenv("API_URL",          "https://api.mock-shc.com/v1/patients")
API_TOKEN        = os.getenv("API_TOKEN",        "")
BATCH_SIZE       = int(os.getenv("BATCH_SIZE",   "100"))
MAX_RPS          = float(os.getenv("MAX_RPS",    "5"))       # requests per second
MAX_RETRIES      = int(os.getenv("MAX_RETRIES",  "5"))
BASE_BACKOFF_S   = float(os.getenv("BASE_BACKOFF_S", "1.0"))
MAX_BACKOFF_S    = float(os.getenv("MAX_BACKOFF_S",  "60.0"))
FAILED_RECORDS_PATH = Path(os.getenv("FAILED_RECORDS_PATH", "output/failed_records.json"))

# ---------------------------------------------------------------------------
# Token-bucket rate limiter
# ---------------------------------------------------------------------------

class _TokenBucket:
    """
    Simple token-bucket rate limiter.

    Tokens refill at *rate* tokens/second up to a maximum of *capacity*.
    Each :py:meth:`acquire` call blocks (async sleep) until a token is
    available.
    """

    def __init__(self, rate: float, capacity: float | None = None) -> None:
        self._rate = rate
        self._capacity = capacity or rate  # burst window == 1 second by default
        self._tokens = self._capacity
        self._last_refill = time.monotonic()

    async def acquire(self) -> None:
        while True:
            now = time.monotonic()
            elapsed = now - self._last_refill
            self._tokens = min(
                self._capacity,
                self._tokens + elapsed * self._rate,
            )
            self._last_refill = now

            if self._tokens >= 1:
                self._tokens -= 1
                return

            # Yield control to the event loop and re-check on the next tick.
            # Using asyncio.sleep(0) is more portable than sleeping for the
            # exact fractional wait — the loop will schedule us back quickly.
            await asyncio.sleep(0)


# ---------------------------------------------------------------------------
# Retry with exponential backoff + jitter
# ---------------------------------------------------------------------------

def _backoff_seconds(attempt: int) -> float:
    """
    Full-jitter exponential backoff.

    delay = random(0, min(MAX_BACKOFF_S, BASE_BACKOFF_S * 2^attempt))

    Full jitter avoids thundering-herd problems when many workers retry
    simultaneously.  See: https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/
    """
    cap = min(MAX_BACKOFF_S, BASE_BACKOFF_S * math.pow(2, attempt))
    return random.uniform(0, cap)


# ---------------------------------------------------------------------------
# Batch helpers
# ---------------------------------------------------------------------------

def _chunk(lst: list, size: int):
    """Yields successive *size*-sized chunks from *lst*."""
    for i in range(0, len(lst), size):
        yield lst[i : i + size]


# ---------------------------------------------------------------------------
# Failed-records log
# ---------------------------------------------------------------------------

class _FailedRecordsLog:
    """
    Accumulates failed records and flushes them to FAILED_RECORDS_PATH as a
    JSON array when the pipeline finishes (or when :py:meth:`flush` is called
    explicitly).
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self._records: list[dict] = []

    def add(self, batch: list[dict], status_code: int, body: str) -> None:
        for record in batch:
            self._records.append(
                {
                    "patient_id": record.get("patient_id"),
                    "status_code": status_code,
                    "error_body": body,
                    "record": record,
                }
            )

    def flush(self) -> None:
        if not self._records:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("w", encoding="utf-8") as fh:
            json.dump(self._records, fh, indent=2, default=str)
        logger.warning(
            "Failed records written",
            extra={"count": len(self._records), "path": str(self._path)},
        )


# ---------------------------------------------------------------------------
# Core async loader
# ---------------------------------------------------------------------------

async def _post_batch(
    client: httpx.AsyncClient,
    bucket: _TokenBucket,
    failed_log: _FailedRecordsLog,
    batch: list[dict],
    batch_index: int,
) -> dict[str, Any]:
    """
    Posts a single batch to the API, retrying on 429 / 5xx.

    Returns a summary dict with counts of successes and failures.
    """
    headers = {
        "Authorization": f"Bearer {API_TOKEN}",
        "Content-Type": "application/json",
    }

    for attempt in range(MAX_RETRIES + 1):
        await bucket.acquire()  # enforce rate limit

        try:
            response = await client.post(
                API_URL,
                json=batch,
                headers=headers,
                timeout=30.0,
            )
        except httpx.RequestError as exc:
            logger.error(
                "Network error posting batch",
                extra={
                    "batch_index": batch_index,
                    "attempt": attempt,
                    "error": str(exc),
                },
            )
            if attempt < MAX_RETRIES:
                delay = _backoff_seconds(attempt)
                logger.info(
                    "Retrying after network error",
                    extra={"delay_s": round(delay, 2), "attempt": attempt + 1},
                )
                await asyncio.sleep(delay)
                continue
            # Exhausted retries — log every record as failed
            failed_log.add(batch, 0, f"Network error: {exc}")
            return {"success": 0, "failed": len(batch)}

        status = response.status_code

        # ── Success ────────────────────────────────────────────────────────
        if 200 <= status < 300:
            logger.info(
                "Batch accepted",
                extra={"batch_index": batch_index, "records": len(batch), "status": status},
            )
            return {"success": len(batch), "failed": 0}

        # ── Bad Request — log and move on ──────────────────────────────────
        if status == 400:
            logger.error(
                "Batch rejected (400) — logged to failed_records",
                extra={"batch_index": batch_index, "records": len(batch)},
            )
            failed_log.add(batch, status, response.text)
            return {"success": 0, "failed": len(batch)}

        # ── Rate limit or server error — retry with backoff ────────────────
        if status in (429,) or status >= 500:
            if attempt < MAX_RETRIES:
                delay = _backoff_seconds(attempt)
                logger.warning(
                    "Transient error — will retry",
                    extra={
                        "batch_index": batch_index,
                        "status": status,
                        "attempt": attempt,
                        "delay_s": round(delay, 2),
                    },
                )
                await asyncio.sleep(delay)
                continue
            # Exhausted retries
            logger.error(
                "Batch failed after max retries",
                extra={"batch_index": batch_index, "status": status},
            )
            failed_log.add(batch, status, response.text)
            return {"success": 0, "failed": len(batch)}

        # ── Other 4xx — treat as permanent failure ─────────────────────────
        logger.error(
            "Unexpected client error",
            extra={"batch_index": batch_index, "status": status},
        )
        failed_log.add(batch, status, response.text)
        return {"success": 0, "failed": len(batch)}

    # Should never reach here
    return {"success": 0, "failed": len(batch)}


async def _run(records: list[dict]) -> dict[str, int]:
    """Orchestrates all batch posts and returns aggregate statistics."""
    batches = list(_chunk(records, BATCH_SIZE))
    bucket = _TokenBucket(rate=MAX_RPS)
    failed_log = _FailedRecordsLog(FAILED_RECORDS_PATH)

    total_success = 0
    total_failed = 0

    logger.info(
        "Starting API ingestion",
        extra={
            "total_records": len(records),
            "batch_size": BATCH_SIZE,
            "batches": len(batches),
            "endpoint": API_URL,
        },
    )

    # We post batches sequentially so the rate limiter is straightforward.
    # For higher throughput, replace with asyncio.gather + a semaphore.
    async with httpx.AsyncClient() as client:
        for idx, batch in enumerate(batches):
            result = await _post_batch(client, bucket, failed_log, batch, idx)
            total_success += result["success"]
            total_failed += result["failed"]

    failed_log.flush()

    logger.info(
        "Ingestion complete",
        extra={"total_success": total_success, "total_failed": total_failed},
    )
    return {"success": total_success, "failed": total_failed}


# ---------------------------------------------------------------------------
# Public synchronous wrapper
# ---------------------------------------------------------------------------

def load(records: list[dict]) -> dict[str, int]:
    """
    Synchronous entry-point for the pipeline runner.

    Internally runs the async loader on a fresh event loop.
    """
    return asyncio.run(_run(records))
