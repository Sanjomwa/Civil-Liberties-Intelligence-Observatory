"""
Regression lock for TD-102: the two CLIO rules that discard signal
measurements by probe version (DISCARDED_BAD_PROBE_VERSION -> NULL).

test_version=0.2.0 -- pre-existing, unrelated, genuinely version-wide
(OONI's own published rule, OONI-confirmed to apply to the whole
version). Untouched by any TD-102 work; included here only as a
regression guard.

test_version=0.2.2 -- since 2026-12-31 it follows the date rule of 0.2.3
below. Two earlier rules were wrong:
- 2026-08-22, first build: the whole version was discarded, 1,785 'ok'
  measurements included. Reverted the same day; the guards against it
  stay in this file.
- 2026-08-22 to 2026-12-31: only signal_backend_status='blocked'
  measurements were discarded, because 0.2.2 was said to test a dead
  server, api.directory.signal.org, unconditionally. It doesn't: none of
  the 1,776 scored 'ok' measurements contacted it, and none of the 9 that
  the rule still reached after ADR-0017. A rule that drops one outcome
  and keeps the other also hides a real block. 5 of the 9 are now
  ANOMALOUS, as OONI has them; 4 are still dropped, by the date.

test_version=0.2.2 or 0.2.3, measurement_start_time >
'2023-11-06T16:00:00' -- a one-time, date-gated OONI data-quality patch.
OONI's own devops team ran a one-time manual ClickHouse
mutation in November 2023 (citing ooni/probe#2627), retroactively
marking a batch of Signal measurements failed/unscoreable because
Signal decommissioned textsecure-service.whispersystems.org on
2023-11-07 and probe versions before 0.2.4 kept testing the dead host.
Genuinely date-gated: 0.2.3's entire pre-cutoff population (12 rows,
checked exhaustively) shows 0% disagreement with OONI's live
classification; a 76-row post-cutoff sample showed 100%. Fixed via an
inline predicate in probe_accuracy_gate's own CASE, not a
dim_ooni_probe_version_accuracy row -- that table has no date grain.

A REAL, EXPECTED, CORRECT INTERACTION WITH TD-93, NOT A REGRESSION:
because probe_accuracy_gate is checked ahead of every FAILED condition
in the ooni_verdict CASE, a subset of 0.2.3's post-cutoff population
that TD-93's own legacy-endpoint-NXDOMAIN carve-out previously
classified FAILED now reclassifies FAILED -> NULL instead, because the
0.2.3 discard check intercepts it first. TD-93's own rule and its own
tests are completely unchanged. See
tests/fixtures/ooni_signal_probe_version_discard/pinned_measurements.json's
0.2.3 entries for live examples.

THIS TEST EXISTS TO STOP A FUTURE REFACTOR FROM SILENTLY WIDENING 0.2.2
BACK TO VERSION-WIDE, MAKING THE GATE DEPEND ON THE BACKEND STATUS
AGAIN, OR MOVING THE DATE. If a future edit changes the 0.2.2
dimension-table entry's boolean back to TRUE, or changes the inline
predicate's versions or date, this file's static assertions must fail.

Two layers of protection, same pattern as
tests/test_ooni_whatsapp_endpoints_blocked_count_removed.py:

1. Static SQL-text assertions (always run, zero credentials).
2. Live-BigQuery behavioral assertions, gated behind RUN_BIGQUERY_TESTS=1.
   signal has a valid, non-degenerate oracle (OONI's own
   /api/v1/measurements), used as ground truth throughout.

PINNED FIXTURE (tests/fixtures/ooni_signal_probe_version_discard/
pinned_measurements.json): 12 real measurement_ids -- 5 of 0.2.2 (1
discarded by OONI's rule SIG-B5; 1 'blocked' before the cutoff, now
ANOMALOUS; 1 'blocked' after it, discarded; 2 'ok', which the first
build session's version-wide rule wrongly discarded and which guard most
directly against its return), 2 discarded via the 0.2.3 date-gated fix (both demonstrating
the real TD-93 interaction above), 2 regression guards proving 0.2.3's
pre-cutoff population is untouched, 2 regression guards proving
0.2.4/0.2.5 are unaffected, and 1 guard proving the pre-existing 0.2.0
rule is undisturbed. (ADR-0017, 2026-11-22: the 0.2.4 guard now expects
NULL -- OONI's current scoring code gives every 0.2.4 measurement zero
accuracy. See tests/test_ooni_zero_accuracy_rules.py.)
"""
import json
import os
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
VERDICTS_CANDIDATE_SQL = (
    REPO_ROOT / "Bruin" / "assets" / "intermediate" / "int.ooni_measurement_verdicts_candidate.sql"
)
DIM_PROBE_VERSION_SQL = (
    REPO_ROOT / "Bruin" / "assets" / "marts" / "dims" / "dim_ooni_probe_version_accuracy.sql"
)
FIXTURE_PATH = (
    REPO_ROOT / "tests" / "fixtures" / "ooni_signal_probe_version_discard"
    / "pinned_measurements.json"
)

requires_bigquery = pytest.mark.skipif(
    os.environ.get("RUN_BIGQUERY_TESTS") != "1",
    reason="Set RUN_BIGQUERY_TESTS=1 to run tests against live BigQuery data",
)

PROJECT_ID = "encoded-joy-485413-k5"


def _normalized(path):
    return re.sub(r"\s+", " ", path.read_text())


def _load_fixture():
    with open(FIXTURE_PATH) as f:
        return json.load(f)["entries"]


# ---------------------------------------------------------------------
# Static layer
# ---------------------------------------------------------------------

def test_signal_0_2_2_dim_table_row_is_false_not_version_wide():
    """0.2.2's dim-table row must read FALSE. The version-wide discard
    (TRUE) was the first build session's over-broad fix (2026-08-22),
    reverted once that session's own validation found it discarded 1,785
    'ok' rows. The date rule lives as an inline predicate -- see
    test_signal_date_gated_predicate_covers_0_2_2_and_0_2_3 below."""
    sql = _normalized(DIM_PROBE_VERSION_SQL)
    assert "STRUCT('signal', '0.2.2', FALSE," in sql, (
        "TD-102 regression: signal/0.2.2's entry in "
        "dim_ooni_probe_version_accuracy is not FALSE -- either the "
        "over-broad version-wide discard has been reinstated, or the "
        "row's shape has drifted unexpectedly."
    )
    assert "STRUCT('signal', '0.2.2', TRUE," not in sql, (
        "TD-102 regression: signal/0.2.2 is back to TRUE (version-wide "
        "discard) in dim_ooni_probe_version_accuracy -- this is the "
        "exact over-broad state that was reverted on 2026-08-22, because "
        "it discards 1,785 'ok' measurements. If this is intentional, "
        "that finding needs to be re-litigated first, not silently "
        "reverted."
    )


def test_probe_accuracy_gate_does_not_read_the_backend_status():
    """A gate that drops 'blocked' and keeps 'ok' hides real failures.
    That was the 0.2.2 rule until 2026-12-31."""
    sql = re.sub(r"--[^\n]*", "", VERDICTS_CANDIDATE_SQL.read_text().split("@bruin */")[1])
    sql = re.sub(r"\s+", " ", sql)
    end = sql.index("END AS probe_accuracy_gate")
    gate = sql[sql.rindex("CASE WHEN za.ooni_zero_accuracy_rule_id", 0, end):end]
    assert "THEN 'SCORED'" in gate, "did not find the whole CASE"
    assert "signal_backend" not in gate, (
        "TD-102 regression: probe_accuracy_gate reads a Signal backend "
        "field, so whether a measurement is discarded depends on its "
        "result."
    )


def test_signal_0_2_0_rule_unchanged():
    sql = _normalized(DIM_PROBE_VERSION_SQL)
    assert (
        "STRUCT('signal' AS test_name, '0.2.0' AS test_version, TRUE AS is_known_bad_version,"
        in sql
    ), (
        "TD-102 regression: signal/0.2.0's pre-existing, unrelated "
        "discard rule has changed -- this fix must not touch it."
    )


def test_signal_date_gated_predicate_covers_0_2_2_and_0_2_3():
    sql = _normalized(VERDICTS_CANDIDATE_SQL)
    assert (
        "WHEN s.test_name = 'signal' AND s.test_version IN ('0.2.2', '0.2.3') "
        "AND s.measurement_start_time > TIMESTAMP('2023-11-06T16:00:00') "
        "THEN 'DISCARDED_BAD_PROBE_VERSION'"
        in sql
    ), (
        "TD-102 regression: the date-gated 0.2.2/0.2.3 discard predicate "
        "in probe_accuracy_gate's CASE (int.ooni_measurement_verdicts_"
        "candidate.sql) has drifted from the exact shape this fix "
        "shipped, or has been removed."
    )


def test_signal_predicate_ranked_ahead_of_dim_lookup_fallback():
    """The inline date-gated predicate must sit between the
    dim.is_known_bad_version IS TRUE branch and the
    dim.is_known_bad_version IS FALSE branch -- i.e. it participates in
    the SAME probe_accuracy_gate CASE, at the SAME precedence tier as
    DISCARDED_BAD_PROBE_VERSION, not bolted onto the outer ooni_verdict
    CASE as a separate, differently-ranked check."""
    sql = _normalized(VERDICTS_CANDIDATE_SQL)
    assert (
        "WHEN dim.is_known_bad_version IS TRUE THEN 'DISCARDED_BAD_PROBE_VERSION' "
        in sql
    )
    idx_true = sql.index("WHEN dim.is_known_bad_version IS TRUE THEN 'DISCARDED_BAD_PROBE_VERSION'")
    idx_date = sql.index("WHEN s.test_name = 'signal' AND s.test_version IN ('0.2.2', '0.2.3')")
    idx_false = sql.index("WHEN dim.is_known_bad_version IS FALSE THEN 'SCORED'")
    assert idx_true < idx_date < idx_false, (
        "TD-102 regression: the date-gated predicate has moved "
        "out of its expected position inside probe_accuracy_gate's own "
        "CASE, which would change this fix's interaction with TD-93/"
        "CONFIRMED/other FAILED checks."
    )


def test_signal_0_2_4_and_0_2_5_untouched_in_dim_table():
    sql = _normalized(DIM_PROBE_VERSION_SQL)
    assert "STRUCT('signal', '0.2.4', FALSE, 'Above the 0.2.2 cutoff -- not discarded by the sourced rule. 1,146 live rows.')," in sql
    assert "STRUCT('signal', '0.2.5', FALSE, 'Above the 0.2.2 cutoff -- not discarded by the sourced rule. 32,186 live rows.')," in sql


# ---------------------------------------------------------------------
# Live layer
# ---------------------------------------------------------------------

@requires_bigquery
def test_live_signal_0_2_2_discarded_only_after_the_cutoff():
    """Both sides of the date for 0.2.2: after it nothing has a verdict,
    and up to it a 'blocked' row is ANOMALOUS unless an OONI rule drops
    it. The last count keeps the first two from passing on no rows."""
    from google.cloud import bigquery

    client = bigquery.Client(project=PROJECT_ID)
    query = f"""
        SELECT
          COUNTIF(late AND ooni_verdict IS NOT NULL) AS late_kept,
          COUNTIF(NOT late AND ooni_zero_accuracy_rule_id IS NULL
                  AND ooni_verdict IS DISTINCT FROM 'ANOMALOUS') AS early_not_anomalous,
          COUNTIF(NOT late AND ooni_verdict = 'ANOMALOUS') AS early_anomalous
        FROM (
          SELECT v.ooni_verdict, v.ooni_zero_accuracy_rule_id,
                 s.measurement_start_time > TIMESTAMP('2023-11-06T16:00:00') AS late
          FROM `{PROJECT_ID}.int.ooni_measurement_verdicts` v
          JOIN `{PROJECT_ID}.stg.ooni_measurement_summary` s USING (measurement_id)
          WHERE s.test_name = 'signal' AND s.test_version = '0.2.2'
            AND s.signal_backend_status = 'blocked'
        )
    """
    row = next(client.query(query).result())
    assert (row.late_kept, row.early_not_anomalous) == (0, 0), (
        f"TD-102 regression (live): of the signal/0.2.2 blocked-status rows, "
        f"{row.late_kept} after the cutoff have a verdict and "
        f"{row.early_not_anomalous} before it, dropped by no OONI rule, are "
        "not ANOMALOUS."
    )
    assert row.early_anomalous == 5, (
        f"expected 5 signal/0.2.2 ANOMALOUS rows before the cutoff "
        f"(measured 2026-12-31), got {row.early_anomalous}"
    )


@requires_bigquery
def test_live_signal_0_2_2_ok_status_restored_not_discarded():
    """signal/0.2.2 rows with signal_backend_status='ok' must NOT be
    discarded -- this is the 1,785-row population the first build
    session's version-wide rule incorrectly threw away. This test is the
    direct regression guard against silently widening 0.2.2 back to
    version-wide."""
    from google.cloud import bigquery

    client = bigquery.Client(project=PROJECT_ID)
    query = f"""
        SELECT COUNT(*) AS n
        FROM `{PROJECT_ID}.int.ooni_measurement_verdicts` v
        JOIN `{PROJECT_ID}.stg.ooni_measurement_summary` s USING (measurement_id)
        WHERE s.test_name = 'signal' AND s.test_version = '0.2.2'
          AND s.signal_backend_status = 'ok'
          AND v.ooni_verdict IS NULL
          -- ADR-0018 (2026-11-23): 9 of these measurements are excluded by
          -- OONI's date-consistency rule GEN-F (device clock), which applies
          -- to every test and version. That is not the version-wide
          -- over-discard this test guards against, so date-rule exclusions
          -- are left out here.
          AND COALESCE(v.ooni_zero_accuracy_rule_id, '') NOT IN ('GEN-F', 'GEN-O')
    """
    n = next(client.query(query).result()).n
    assert n == 0, (
        f"TD-102 regression (live): {n} signal/0.2.2 ok-status rows are "
        "discarded (NULL) -- the version-wide over-discard has "
        "regressed; these rows should be scored, not thrown away."
    )


@requires_bigquery
def test_live_signal_0_2_3_post_cutoff_fully_discarded():
    from google.cloud import bigquery

    client = bigquery.Client(project=PROJECT_ID)
    query = f"""
        SELECT COUNT(*) AS n
        FROM `{PROJECT_ID}.int.ooni_measurement_verdicts` v
        JOIN `{PROJECT_ID}.stg.ooni_measurement_summary` s USING (measurement_id)
        WHERE s.test_name = 'signal' AND s.test_version = '0.2.3'
          AND s.measurement_start_time > TIMESTAMP('2023-11-06T16:00:00')
          AND v.ooni_verdict IS NOT NULL
    """
    n = next(client.query(query).result()).n
    assert n == 0, (
        f"TD-102 regression (live): {n} signal/0.2.3 post-cutoff rows "
        "have a non-NULL ooni_verdict -- the date-gated discard is not "
        "fully applied."
    )


@requires_bigquery
def test_live_signal_0_2_3_pre_cutoff_untouched():
    """Regression guard for the additive claim on the OTHER side of the
    date gate: 0.2.3's pre-cutoff population must still resolve to a
    real verdict (not NULL) -- this fix must not over-discard."""
    from google.cloud import bigquery

    client = bigquery.Client(project=PROJECT_ID)
    query = f"""
        SELECT COUNT(*) AS n
        FROM `{PROJECT_ID}.int.ooni_measurement_verdicts` v
        JOIN `{PROJECT_ID}.stg.ooni_measurement_summary` s USING (measurement_id)
        WHERE s.test_name = 'signal' AND s.test_version = '0.2.3'
          AND s.measurement_start_time <= TIMESTAMP('2023-11-06T16:00:00')
          AND v.ooni_verdict IS NULL
    """
    n = next(client.query(query).result()).n
    assert n == 0, (
        f"TD-102 regression (live): {n} signal/0.2.3 pre-cutoff rows "
        "were discarded -- the date gate is over-firing and swallowing "
        "genuine pre-cutoff detections."
    )


@requires_bigquery
def test_pinned_measurements_classify_as_expected():
    from google.cloud import bigquery

    client = bigquery.Client(project=PROJECT_ID)
    entries = _load_fixture()
    ids = [e["measurement_id"] for e in entries]
    query = f"""
        SELECT measurement_id, ooni_verdict
        FROM `{PROJECT_ID}.int.ooni_measurement_verdicts`
        WHERE measurement_id IN UNNEST(@ids)
    """
    job_config = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ArrayQueryParameter("ids", "STRING", ids),
    ])
    actual = {row.measurement_id: row.ooni_verdict for row in client.query(query, job_config=job_config).result()}

    for entry in entries:
        mid = entry["measurement_id"]
        assert mid in actual, f"pinned measurement_id {mid} not found live -- data may have moved/been re-ingested."
        assert actual[mid] == entry["expected_ooni_verdict"], (
            f"{mid} (test_version={entry['test_version']}, {entry['note']}): "
            f"expected {entry['expected_ooni_verdict']!r}, got {actual[mid]!r}"
        )
