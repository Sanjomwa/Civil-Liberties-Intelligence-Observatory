"""TD-189 (2026-12-20): audit Phase 1c, part B (ADR-0020).

Static checks of the SQL text (no BigQuery), plus offline checks of the ASN
service's rate rule and the ASN page:

- reporting.asn_behavior_profile_mart (v8 rules, v9 label): the score is the non-TCP
  blocking-signal rate per 1,000 observations, banded against the country
  rate with thresholds fixed in advance; no sensitivity prior, no log
  volume term, no coupling term; display_asn and network_class never NULL.
- intelligence.protocol_lag_relationships (v2): TCP pairs dropped, NaN
  stored as NULL, zero variance below 1e-12, sample count of non-NULL pairs.
- intelligence.protocol_relationships (v3): final_confidence_level is the
  regime's level; final_confidence_score is NULL where it is NOT_APPLICABLE.
- reporting.mart_protocol_interference_trends (v9): a non-escalated day's
  stress leaves out escalated cells.
"""
import re
import sys
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
ASSETS = REPO_ROOT / "Bruin" / "assets"
ASN_MART_SQL = ASSETS / "reporting" / "asn_behavior_profile_mart.sql"
LAG_SQL = ASSETS / "intelligence" / "protocol_lag_relationships.sql"
RELATIONSHIPS_SQL = ASSETS / "intelligence" / "protocol_relationships.sql"
TRENDS_SQL = ASSETS / "reporting" / "protocol_interference_trends_mart.sql"
STREAMLIT_DIR = REPO_ROOT / "streamlit"
sys.path.insert(0, str(STREAMLIT_DIR))


def _body(path):
    """SQL after the @bruin header, with comments removed and whitespace collapsed."""
    text = path.read_text().split("@bruin */", 1)[1]
    text = re.sub(r"--[^\n]*", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _header(path):
    return path.read_text().split("@bruin */", 1)[0]


def _case_ending(sql, alias):
    """The WHEN branches of the CASE ... END AS <alias> expression."""
    m = re.search(r"CASE ((?:(?!CASE ).)*?) END AS " + re.escape(alias) + r"\b", sql)
    assert m, f"no CASE ... END AS {alias}"
    return [w.strip() for w in m.group(1).split("WHEN ")[1:]]


# --------------------------------------------------------------------------
# reporting.asn_behavior_profile_mart
# --------------------------------------------------------------------------

def test_asn_mart_has_no_prior_volume_or_coupling_term():
    sql = _body(ASN_MART_SQL)
    assert "censorship_sensitivity_score" not in sql
    assert "LOG(" not in sql and "LN(" not in sql
    assert "coupled_escalation_days *" not in sql
    assert "* 0.02" not in sql
    for dropped in (
        "behavioral_priority_score",
        "behavioral_class",
        "maturity_adjusted_signal",
        "normalized_weighted_signal",
        "censorship_intensity_tier",
        "summary_insight",
    ):
        assert dropped not in sql, dropped


def test_asn_mart_band_constants_fixed():
    sql = _body(ASN_MART_SQL)
    assert "5.0 AS high_rate_vs_kenya_min" in sql
    assert "2.0 AS elevated_rate_vs_kenya_min" in sql
    assert "1.0 AS moderate_rate_vs_kenya_min" in sql
    assert "30 AS min_observed_days_non_tcp" in sql
    assert "1000 AS min_observations_non_tcp" in sql
    assert _case_ending(sql, "score_band") == [
        "NOT b.evidence_sufficient THEN 'INSUFFICIENT_EVIDENCE'",
        "b.rate_vs_kenya >= t.high_rate_vs_kenya_min THEN 'HIGH'",
        "b.rate_vs_kenya >= t.elevated_rate_vs_kenya_min THEN 'ELEVATED'",
        "b.rate_vs_kenya >= t.moderate_rate_vs_kenya_min THEN 'MODERATE' ELSE 'LOW'",
    ]
    assert (
        "( r.observed_days_non_tcp >= t.min_observed_days_non_tcp "
        "AND r.observations_non_tcp >= t.min_observations_non_tcp ) AS evidence_sufficient"
    ) in sql


def test_asn_mart_rate_is_non_tcp_pooled():
    sql = _body(ASN_MART_SQL)
    assert sql.count("AND protocol != 'tcp'") == 2  # the ASN and the country rate
    assert "COUNT(DISTINCT IF(observation_count > 0, measurement_date, NULL)) AS observed_days_non_tcp" in sql
    assert (
        "1000 * SAFE_DIVIDE( e.blocking_signals_non_tcp, e.observations_non_tcp ) "
        "AS blocking_signal_rate_per_1000"
    ) in sql
    assert (
        "1000 * SAFE_DIVIDE( SUM(blocking_signal_events), SUM(observation_count) ) "
        "AS kenya_blocking_signal_rate_per_1000"
    ) in sql
    assert "'asn_behavior_profile_mart_v10' AS reporting_version" in sql


def test_asn_mart_display_fields_never_null():
    sql = _body(ASN_MART_SQL)
    assert (
        "COALESCE( d.asn, IF(b.asn = 'unknown', 'Unknown ASN', CONCAT('AS', b.asn)) ) "
        "AS display_asn"
    ) in sql
    assert "COALESCE(d.network_class, 'UNCLASSIFIED') AS network_class" in sql
    header = _header(ASN_MART_SQL)
    assert "name: display_fields_and_band_valid" in header
    assert "'HIGH', 'ELEVATED', 'MODERATE', 'LOW', 'INSUFFICIENT_EVIDENCE'" in header


# --------------------------------------------------------------------------
# intelligence.protocol_lag_relationships
# --------------------------------------------------------------------------

def test_lag_table_lows():
    sql = _body(LAG_SQL)
    assert "WHERE protocol != 'tcp'" in sql
    assert "IF(IS_NAN(corr_or_nan), NULL, corr_or_nan) AS raw_lag_correlation" in sql
    assert "< 1e-12" in sql and "= 0.0" not in sql
    assert (
        "COUNTIF( target_anomaly_score IS NOT NULL AND driver_anomaly_score IS NOT NULL ) "
        "OVER relationship_window AS relationship_sample_count"
    ) in sql
    assert "COUNT(*) OVER relationship_window" not in sql
    assert "relationship_sample_count < min_relationship_sample_count" in sql
    assert "31 AS relationship_window_days" in sql
    assert "RANGE BETWEEN 30 PRECEDING AND CURRENT ROW" in sql
    assert "'protocol_lag_relationships_v2' AS intelligence_version" in sql


# --------------------------------------------------------------------------
# intelligence.protocol_relationships
# --------------------------------------------------------------------------

def test_relationships_confidence_is_regime_level():
    sql = _body(RELATIONSHIPS_SQL)
    assert "r.confidence_level AS final_confidence_level" in sql
    assert "END AS final_confidence_level" not in sql
    assert (
        "IF( r.confidence_level = 'NOT_APPLICABLE', CAST(NULL AS FLOAT64), LEAST("
    ) in sql
    assert "'protocol_relationships_v3' AS intelligence_version" in sql


# --------------------------------------------------------------------------
# reporting.mart_protocol_interference_trends
# --------------------------------------------------------------------------

def test_trends_non_escalated_stress_excludes_escalated_cells():
    sql = _body(TRENDS_SQL)
    assert (
        "MAX(IF( protocol_state != 'ISOLATED_SIGNAL' AND NOT is_escalated, "
        "protocol_stress_score, NULL )) AS stress_max_non_escalated"
    ) in sql
    assert "ELSE s.driving.stress_max_non_escalated END AS protocol_stress_score" in sql


# --------------------------------------------------------------------------
# Offline: the service's rate rule and the ASN page
# --------------------------------------------------------------------------

st_testing = pytest.importorskip("streamlit.testing.v1")
import services.marts  # noqa: E402
from services.bq import DataUnavailable  # noqa: E402

SNAPSHOT = pd.Timestamp("2026-12-20 00:00:00", tz="UTC")


def _asn_rows():
    base = {
        "dominant_protocol": "tls",
        "kenya_blocking_signal_rate_per_1000": 2.0,
        "data_reliability_score": 0.5,
        "avg_weighted_blocking": 0.0,
        "coverage_ratio": 0.5,
        "latest_protocol": "tls",
        "latest_intelligence_state": "NO_ACTIVE_ESCALATION",
        "latest_confidence_level": "LOW",
        "app_requests": 100,
        "app_requests_failed_not_counted": 3,
        "app_requests_failed_share": 0.03,
        "country_app_requests_failed_share": 0.02,
        "worst_week_app": "telegram",
        "worst_week_start_date": pd.Timestamp("2024-11-16"),
        "worst_week_requests": 40,
        "worst_week_failed_not_counted": 2,
        "country_blocking_signals_dnscheck": 8,
        "country_blocking_signals_non_tcp": 10,
        "reporting_version": "asn_behavior_profile_mart_v10",
        "intelligence_version": "protocol_relationships_v3",
        "snapshot_at": SNAPSHOT,
    }
    return [
        {**base, "asn": "64500", "display_asn": "AS64500",
         "blocking_signal_rate_per_1000": 12.0, "rate_vs_kenya": 6.0,
         "observations_non_tcp": 5000, "blocking_signals_non_tcp": 60,
         "blocking_signals_dnscheck": 20, "blocking_signals_app_tests": 40,
         "observed_days_non_tcp": 90, "evidence_sufficient": True,
         "score_band": "HIGH"},
        {**base, "asn": "64501", "display_asn": "AS64501",
         "blocking_signal_rate_per_1000": None, "rate_vs_kenya": None,
         "observations_non_tcp": 0, "blocking_signals_non_tcp": 0,
         "blocking_signals_dnscheck": 0, "blocking_signals_app_tests": 0,
         "observed_days_non_tcp": 0, "evidence_sufficient": False,
         "score_band": "INSUFFICIENT_EVIDENCE"},
    ]


def _call_service(frame):
    services.marts.get_asn_behavior.clear()
    with patch.object(services.marts, "run_query", return_value=frame):
        try:
            return services.marts.get_asn_behavior()
        finally:
            services.marts.get_asn_behavior.clear()


def test_service_accepts_null_rate_without_observations():
    out = _call_service(pd.DataFrame(_asn_rows()))
    assert len(out) == 2


def test_service_rejects_null_rate_with_observations():
    rows = _asn_rows()
    rows[1]["observations_non_tcp"] = 10
    with pytest.raises(DataUnavailable):
        _call_service(pd.DataFrame(rows))


def test_asn_page_renders_rate_and_no_coupling_section():
    frame = pd.DataFrame(_asn_rows())
    with patch.object(services.marts, "get_asn_behavior", return_value=frame):
        at = st_testing.AppTest.from_file(
            str(STREAMLIT_DIR / "pages/asn_behavioral_intelligence.py"),
            default_timeout=30,
        ).run()

    assert not at.exception
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Blocking signals per 1,000 observations (experimental)"] == "12.00"
    assert metrics["Compared with Kenya"] == "6.0× Kenya rate"
    assert (
        metrics["Blocking-signal rate against Kenya (experimental)"]
        == "5× the Kenya rate or more"
    )
    assert "Protocol with highest mean signal rate" in metrics
    assert "Evidence reliability" in metrics
    captions = " ".join(c.value for c in at.caption)
    assert "Kenya rate: 2.000 blocking signals per 1,000 observations" in captions
    assert "(all networks pooled, including this one; TCP excluded)" in captions
    assert not any("Escalation Relationship Profile" in s.value for s in at.subheader)
    table = at.dataframe[0].value
    assert list(table["score_band"]) == [
        "5× the Kenya rate or more",
        "Not enough tests to say",
    ]
    assert list(table["rate_vs_kenya"]) == [
        "6.0× Kenya rate", "Not enough tests to say",
    ]
