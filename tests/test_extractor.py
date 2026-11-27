"""
Unit tests for etl/extractor.py
================================
Tests cover:
  - All three DOB date formats + heuristic fallback
  - Currency stripping
  - Deduplication (keep most-recently-modified record)
  - Missing field handling
  - Full CSV round-trip using the sample data
"""

import pytest
from etl.extractor import _parse_date, _parse_balance, extract

# ---------------------------------------------------------------------------
# _parse_date tests
# ---------------------------------------------------------------------------

class TestParseDOB:
    """Date normalisation — all outputs must be YYYY-MM-DD or None."""

    def test_iso_format(self):
        assert _parse_date("1980-05-15", "P-TEST") == "1980-05-15"

    def test_us_slash_format(self):
        assert _parse_date("12/31/1992", "P-TEST") == "1992-12-31"

    def test_eu_dash_format(self):
        assert _parse_date("25-04-1975", "P-TEST") == "1975-04-25"

    def test_us_slash_format_ambiguous(self):
        # 07/04/1988 — day 04 ≤ 12, but MM/DD tried first
        result = _parse_date("07/04/1988", "P-TEST")
        assert result == "1988-07-04"

    def test_eu_slash_format(self):
        assert _parse_date("04/25/1975", "P-TEST") == "1975-04-25"

    def test_dd_mm_yyyy_heuristic(self):
        assert _parse_date("15-08-1999", "P-TEST") == "1999-08-15"

    def test_missing_dob_returns_none(self):
        assert _parse_date("", "P-TEST") is None
        assert _parse_date("   ", "P-TEST") is None

    def test_unparseable_dob_returns_none(self):
        assert _parse_date("not-a-date", "P-TEST") is None


# ---------------------------------------------------------------------------
# _parse_balance tests
# ---------------------------------------------------------------------------

class TestParseBalance:
    """Currency normalisation — all outputs must be float or None."""

    def test_dollar_sign(self):
        assert _parse_balance("$150.50", "P-TEST") == 150.50

    def test_euro_sign(self):
        assert _parse_balance("€300.00", "P-TEST") == 300.00

    def test_comma_separator(self):
        assert _parse_balance("2,450.75", "P-TEST") == 2450.75

    def test_negative_balance(self):
        assert _parse_balance("$-15.00", "P-TEST") == -15.00

    def test_zero_balance(self):
        assert _parse_balance("$0.00", "P-TEST") == 0.00
        assert _parse_balance("0.00", "P-TEST") == 0.00

    def test_plain_float(self):
        assert _parse_balance("1250.00", "P-TEST") == 1250.00

    def test_missing_balance_returns_none(self):
        assert _parse_balance("", "P-TEST") is None


# ---------------------------------------------------------------------------
# Full CSV round-trip using the provided sample data
# ---------------------------------------------------------------------------

SAMPLE_CSV = """\
patient_id,first_name,last_name,dob,email,phone,account_balance,last_modified
P-1001,John,Doe,1980-05-15,john.doe@email.com,555-0100,$150.50,2026-09-28T08:00:00Z
P-1002,Jane,Smith,12/31/1992,,,"1,250.00",2026-10-02T11:30:00Z
P-1003,Alice,Jones,25-04-1975,alice.j@email.com,555-0102,€300.00,2026-10-03T09:15:00Z
P-1001,John,Doe,1980-05-15,john.doe@newemail.com,555-0100,0.00,2026-10-05T14:20:00Z
P-1004,Bob,Brown,1960-11-02,bob.b@email.com,555-0103,"2,450.75",2026-10-01T10:00:00Z
P-1005,Charlie,Davis,07/04/1988,,555-0104,$0.00,2026-10-01T10:00:00Z
P-1006,Diana,Prince,1985-08-20,diana.p@email.com,,$45.50,2026-09-15T08:00:00Z
P-1003,Alice,Jones,04/25/1975,alice.j@email.com,555-0102,$300.00,2026-09-20T10:00:00Z
P-1007,Evan,Wright,15-08-1999,evan.w@email.com,555-0105,$-15.00,2026-10-06T16:45:00Z
"""


@pytest.fixture
def records():
    return extract(SAMPLE_CSV)


class TestFullExtraction:
    def test_deduplication_keeps_7_unique_records(self, records):
        """9 rows in → 7 unique patient_ids out (P-1001 and P-1003 each appear twice)."""
        assert len(records) == 7

    def test_dedup_p1001_keeps_newer_email(self, records):
        p1001 = next(r for r in records if r["patient_id"] == "P-1001")
        assert p1001["email"] == "john.doe@newemail.com"

    def test_dedup_p1003_keeps_newer_record(self, records):
        p1003 = next(r for r in records if r["patient_id"] == "P-1003")
        # Newer record is 2026-10-03; that row has dob 25-04-1975 → 1975-04-25
        assert p1003["dob"] == "1975-04-25"

    def test_all_dobs_are_iso(self, records):
        import re
        iso_re = re.compile(r"^\d{4}-\d{2}-\d{2}$")
        for r in records:
            if r["dob"] is not None:
                assert iso_re.match(r["dob"]), f"Non-ISO DOB for {r['patient_id']}: {r['dob']}"

    def test_all_balances_are_float(self, records):
        for r in records:
            if r["account_balance"] is not None:
                assert isinstance(r["account_balance"], float)

    def test_bob_brown_comma_balance(self, records):
        bob = next(r for r in records if r["patient_id"] == "P-1004")
        assert bob["account_balance"] == 2450.75

    def test_evan_negative_balance(self, records):
        evan = next(r for r in records if r["patient_id"] == "P-1007")
        assert evan["account_balance"] == -15.00

    def test_missing_email_is_none(self, records):
        jane = next(r for r in records if r["patient_id"] == "P-1002")
        assert jane["email"] is None

    def test_missing_phone_is_none(self, records):
        diana = next(r for r in records if r["patient_id"] == "P-1006")
        assert diana["phone"] is None
