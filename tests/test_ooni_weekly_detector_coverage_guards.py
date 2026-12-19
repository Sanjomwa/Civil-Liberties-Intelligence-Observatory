"""TD-188 part B (2026-12-19): guards for the weekly signals, coverage and
app-block detector feature tables (audit findings P1B2-012 to P1B2-024).

Static layer: the asset text carries the fixes.
- features.ooni_weekly_signals (v2): a 12-calendar-week baseline frame,
  RANGE BETWEEN 84 PRECEDING AND 1 PRECEDING, for both series (P1B2-012).
- features.ooni_app_block_detector_daily (v1.1, ADR-0019): exact median,
  app_specific_flag needs a measurable comparator, the validation seed is
  joined only inside its checked period (P1B2-020, -022, -023).
- features.detector_validation_v1: a uniqueness check on (test_name, iso2).
- features.ooni_coverage_weekly: in_observed_span (P1B2-018).

Stub-free layer: the seed CSV itself is unique on (test_name, iso2) with
ordered dates, and the weekly asset's window frame, run in DuckDB on a
series with a gap, keeps only the 12 calendar weeks before each week.
"""
import csv
import re
from datetime import date, timedelta
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
ASSETS = REPO_ROOT / "Bruin" / "assets"
WEEKLY_SQL = ASSETS / "features" / "ooni_weekly_signals.sql"
DETECTOR_SQL = ASSETS / "features" / "ooni_app_block_detector_daily.sql"
COVERAGE_SQL = ASSETS / "features" / "ooni_coverage_weekly.sql"
SEED_YML = ASSETS / "reference" / "detector_validation_v1.asset.yml"
SEED_CSV = ASSETS / "reference" / "detector_validation_v1.csv"

FRAME = "RANGE BETWEEN 84 PRECEDING AND 1 PRECEDING"


def _normalized(path):
    return re.sub(r"\s+", " ", path.read_text())


def _header(path):
    return _normalized(path).split("@bruin */", 1)[0]


def _body(path):
    """SQL after the @bruin header, whitespace-normalized."""
    return _normalized(path).split("@bruin */", 1)[1]


def _no_line_comments(sql_text):
    return "\n".join(line.split("--", 1)[0] for line in sql_text.splitlines())


# ---------------------------------------------------------------------
# features.ooni_weekly_signals
# ---------------------------------------------------------------------

def test_weekly_uses_calendar_frame_for_both_series():
    body = _body(WEEKLY_SQL)
    for window in ("anomalous_12w", "blocked_12w"):
        match = re.search(
            rf"{window} AS \( PARTITION BY test_name ORDER BY UNIX_DATE\(week_start_date\) (.*?) \)",
            body,
        )
        assert match, f"window {window} not found"
        assert match.group(1) == FRAME, f"{window}: {match.group(1)!r}"
    assert "ROWS BETWEEN" not in body


def test_weekly_frame_matches_configured_window_weeks():
    body = _body(WEEKLY_SQL)
    weeks = int(re.search(r"(\d+) AS baseline_window_weeks", body).group(1))
    assert f"RANGE BETWEEN {weeks * 7} PRECEDING" in body


def test_weekly_version_is_v2():
    body = _body(WEEKLY_SQL)
    assert "'ooni_weekly_signals_v2' AS feature_version" in body
    assert "ooni_weekly_signals_v1" not in body


def test_weekly_header_drops_stale_claims():
    header = _header(WEEKLY_SQL)
    assert "verified live against that table" not in header
    assert "min observed: 35" not in header
    assert "expected to never fire" not in header
    # P1B2-013 and P1B2-014 are documented, not fixed.
    assert "P1B2-013" in header
    assert "P1B2-014" in header


# ---------------------------------------------------------------------
# features.ooni_app_block_detector_daily
# ---------------------------------------------------------------------

def test_detector_uses_exact_median():
    body = _no_line_comments(DETECTOR_SQL.read_text().split("@bruin */", 1)[1])
    assert "APPROX_QUANTILES" not in body
    assert re.search(
        r"PERCENTILE_CONT\(b\.r, 0\.5\)\s+OVER \(PARTITION BY a\.d, a\.test_name\)", body
    )


def test_detector_app_specific_flag_requires_measurable_comparator():
    body = _body(DETECTOR_SQL)
    match = re.search(r"\(IFNULL\(det\.flag, FALSE\)(.*?)\) AS app_specific_flag", body)
    assert match, "app_specific_flag expression not found"
    assert "c.comparators_measurable >= 1" in match.group(1)
    assert "WHERE det.n_scored >= 20 AND det.base_days >= 14" in body
    assert "c.comparators_measurable_tests" in body


def test_detector_joins_seed_within_checked_period():
    body = _body(DETECTOR_SQL)
    join = body.split("features.detector_validation_v1` AS v", 1)[1]
    assert "det.d BETWEEN v.checked_from AND v.checked_to" in join
    # In the ON clause, so the LEFT JOIN stays a LEFT JOIN.
    assert "WHERE" not in join


def test_detector_version_is_v1_1():
    body = _body(DETECTOR_SQL)
    assert "'v1.1' AS detector_version" in body
    assert "'v1.0' AS detector_version" not in body
    assert "ADR-0019" in _header(DETECTOR_SQL)


# ---------------------------------------------------------------------
# features.detector_validation_v1 (seed)
# ---------------------------------------------------------------------

def test_seed_asset_has_uniqueness_check():
    text = _normalized(SEED_YML)
    assert "custom_checks:" in text
    assert "GROUP BY 1, 2 HAVING COUNT(*) > 1" in text
    assert "SELECT test_name, iso2" in text


def test_seed_csv_unique_and_ordered():
    with SEED_CSV.open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    keys = [(r["test_name"], r["iso2"]) for r in rows]
    assert len(keys) == len(set(keys))
    for r in rows:
        assert date.fromisoformat(r["checked_from"]) <= date.fromisoformat(r["checked_to"])


# ---------------------------------------------------------------------
# features.ooni_coverage_weekly
# ---------------------------------------------------------------------

def test_coverage_has_in_observed_span():
    header = _header(COVERAGE_SQL)
    body = _body(COVERAGE_SQL)
    assert "- name: in_observed_span type: boolean" in header
    assert (
        "s.week_start BETWEEN sp.first_active_week AND sp.last_active_week AS in_observed_span"
        in body
    )


# ---------------------------------------------------------------------
# Stub-free: the weekly frame's semantics on a gappy series (DuckDB)
# ---------------------------------------------------------------------

def test_weekly_frame_excludes_weeks_older_than_12_calendar_weeks():
    duckdb = pytest.importorskip("duckdb")
    frame = re.search(r"RANGE BETWEEN \d+ PRECEDING AND 1 PRECEDING", _body(WEEKLY_SQL)).group(0)

    start = date(2024, 1, 6)  # a Saturday
    weeks = [start + timedelta(weeks=i) for i in range(30)]
    # An 8-week gap: weeks 10..17 missing, as in a series that went quiet.
    kept = [w for i, w in enumerate(weeks) if not 10 <= i <= 17]

    con = duckdb.connect()
    con.execute("CREATE TABLE s (d DATE)")
    con.executemany("INSERT INTO s VALUES (?)", [(w,) for w in kept])
    rows = con.execute(
        f"""
        SELECT d,
          COUNT(*) OVER (ORDER BY (d - DATE '1970-01-01') {frame}) AS n,
          MIN(d) OVER (ORDER BY (d - DATE '1970-01-01') {frame}) AS earliest
        FROM s ORDER BY d
        """
    ).fetchall()

    for d, n, earliest in rows:
        expected = [w for w in kept if d - timedelta(days=84) <= w < d]
        assert n == len(expected), d
        if expected:
            assert earliest == expected[0], d
            assert (d - earliest).days <= 84
    # The first week after the gap sees only the weeks within 84 days.
    first_after_gap = weeks[18]
    n_after_gap = dict((d, n) for d, n, _ in rows)[first_after_gap]
    assert n_after_gap == 4  # weeks 6..9; a 12-row frame would have taken 12
