"""TD-166 (2026-12-02): deterministic tie-breaks in the OONI marts.

Three columns used to depend on BigQuery's arbitrary choice among tied rows,
so identical rebuilds could disagree:

* features.protocol_daily_signals.network_name (was ANY_VALUE);
* reporting.asn_behavior_profile_mart.dominant_protocol (ROW_NUMBER with no
  tie-breaker; now NULL when no protocol on the ASN ever showed a signal);
* reporting.asn_behavior_profile_mart.latest_protocol (ARRAY_AGG ... LIMIT 1
  ordered by date only).

The SQL-text guards below fail cheaply if a tie-breaker is dropped. The
dashboard tests check that a NULL dominant_protocol renders as a label, not a
blank, "None" or an error. All tests here run offline.
"""

import re
import sys
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
STREAMLIT_DIR = REPO_ROOT / "streamlit"
sys.path.insert(0, str(STREAMLIT_DIR))

from components.labels import NO_SIGNAL_PROTOCOL_LABEL, protocol_label  # noqa: E402

FEATURES_SQL = REPO_ROOT / "Bruin/assets/features/protocol_daily_signals.sql"
ASN_MART_SQL = REPO_ROOT / "Bruin/assets/reporting/asn_behavior_profile_mart.sql"


def _sql_body(path: Path) -> str:
    """The asset SQL without the @bruin header and without -- comments,
    whitespace collapsed, so assertions are about executable SQL only."""
    text = path.read_text()
    text = text.split("@bruin */", 1)[1]
    text = re.sub(r"--[^\n]*", "", text)
    return re.sub(r"\s+", " ", text)


# ---------------------------------------------------------------------------
# SQL-text guards
# ---------------------------------------------------------------------------


def test_network_name_is_not_any_value():
    assert "ANY_VALUE(network_name)" not in _sql_body(FEATURES_SQL)


def test_network_name_mode_has_name_tiebreak_per_asn_day():
    body = _sql_body(FEATURES_SQL)
    assert (
        "PARTITION BY measurement_date, country, asn "
        "ORDER BY name_reports DESC, network_name ASC"
    ) in body
    assert "LEFT JOIN daily_network_name AS n USING (measurement_date, country, asn)" in body


def test_dominant_protocol_rank_has_protocol_tiebreak():
    body = _sql_body(ASN_MART_SQL)
    assert re.search(
        r"ROW_NUMBER\(\) OVER \( PARTITION BY asn "
        r"ORDER BY avg_protocol_signal_rate DESC NULLS LAST, protocol ASC \)",
        body,
    )


def test_dominant_protocol_is_null_when_no_signal():
    body = _sql_body(ASN_MART_SQL)
    assert (
        "IF( COALESCE(ranked.max_avg_protocol_signal_rate, 0) = 0, NULL, "
        "ranked.protocol ) AS dominant_protocol"
    ) in body
    assert (
        "MAX(avg_protocol_signal_rate) OVER ( PARTITION BY asn ) "
        "AS max_avg_protocol_signal_rate"
    ) in body


def test_latest_protocol_order_is_total():
    body = _sql_body(ASN_MART_SQL)
    assert (
        "ORDER BY measurement_date DESC, signal_rate DESC NULLS LAST, "
        "protocol ASC, test_family ASC LIMIT 1"
    ) in body


def test_latest_protocol_is_null_when_no_signal():
    body = _sql_body(ASN_MART_SQL)
    assert (
        "IF( COALESCE(i.latest_intelligence.signal_rate, 0) = 0, NULL, "
        "i.latest_intelligence.protocol ) AS latest_protocol"
    ) in body


def test_blocking_share_is_computed_before_rank_filter():
    body = _sql_body(ASN_MART_SQL)
    assert (
        "SAFE_DIVIDE( protocol_blocked_events, "
        "SUM(protocol_blocked_events) OVER (PARTITION BY asn) ) AS blocking_share"
    ) in body
    assert "ranked.blocking_share ) AS primary_blocking_protocol_share" in body


# ---------------------------------------------------------------------------
# Display label
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", [None, float("nan"), pd.NA])
def test_protocol_label_for_null(value):
    assert protocol_label(value) == NO_SIGNAL_PROTOCOL_LABEL == "None (no signal observed)"


def test_protocol_label_passes_protocol_through():
    assert protocol_label("tls") == "tls"


# ---------------------------------------------------------------------------
# Offline AppTest renders with mocked services
# ---------------------------------------------------------------------------

AppTest = pytest.importorskip("streamlit.testing.v1").AppTest
import services.marts  # noqa: E402

SNAPSHOT = pd.Timestamp("2026-12-02 00:00:00", tz="UTC")


def _asn_frame():
    base = {
        "blocking_signal_rate_per_1000": 0.0,
        "kenya_blocking_signal_rate_per_1000": 1.0,
        "rate_vs_kenya": 0.0,
        "observations_non_tcp": 2000,
        "blocking_signals_non_tcp": 0,
        "blocking_signals_dnscheck": 0,
        "blocking_signals_app_tests": 0,
        "country_blocking_signals_dnscheck": 8,
        "country_blocking_signals_non_tcp": 10,
        "observed_days_non_tcp": 40,
        "evidence_sufficient": True,
        "score_band": "LOW",
        "data_reliability_score": 0.5,
        "avg_weighted_blocking": 0.0,
        "coverage_ratio": 0.5,
        "latest_intelligence_state": "NO_ACTIVE_ESCALATION",
        "latest_confidence_level": "LOW",
        "app_requests": 0,
        "app_requests_failed_not_counted": 0,
        "app_requests_failed_share": None,
        "country_app_requests_failed_share": 0.02,
        "worst_week_app": None,
        "worst_week_start_date": None,
        "worst_week_requests": None,
        "worst_week_failed_not_counted": None,
        "reporting_version": "asn_behavior_profile_mart_v10",
        "intelligence_version": "protocol_relationships_v3",
        "snapshot_at": SNAPSHOT,
    }
    rows = [
        {**base, "asn": "64500", "display_asn": "64500",
         "dominant_protocol": None, "latest_protocol": "dns"},
        {**base, "asn": "64501", "display_asn": "64501",
         "dominant_protocol": "tls", "latest_protocol": "tls"},
    ]
    return pd.DataFrame(rows)


def test_asn_page_renders_null_dominant_protocol_label():
    with patch.object(services.marts, "get_asn_behavior", return_value=_asn_frame()):
        at = AppTest.from_file(
            str(STREAMLIT_DIR / "pages/asn_behavioral_intelligence.py"),
            default_timeout=30,
        ).run()

    assert not at.exception
    # The first ASN in the selectbox is the NULL-dominant one.
    metric = next(
        m for m in at.metric if m.label == "Protocol with highest mean signal rate"
    )
    assert metric.value == NO_SIGNAL_PROTOCOL_LABEL
    table = at.dataframe[0].value
    assert list(table["dominant_protocol"]) == [NO_SIGNAL_PROTOCOL_LABEL, "tls"]


def test_protocol_intelligence_page_renders_offline():
    dates = pd.to_datetime(["2025-06-01", "2025-06-02"])
    regimes = pd.DataFrame(
        [
            {
                "date_key": d,
                "protocol": p,
                "protocol_stress_score": 0.0,
                "protocol_state": "NORMAL_RANGE",
                "state_driving_family": "dns",
                "trend_state": "STABLE",
                "anomaly_score": 0.0,
                "confidence_level": "LOW",
                "regime_confidence": 0.5,
                "severe_obs_share": 0.0,
                "elevated_obs_share": 0.0,
                "insufficient_obs_share": 0.0,
                "sample_quality_score": 0.5,
                "measurement_volume": 10,
                "observation_volume": 20,
                "reporting_version": "v",
                "feature_version": "v",
                "intelligence_version": "v",
                "snapshot_at": SNAPSHOT,
            }
            for d in dates
            for p in ("dns", "tls")
        ]
    )
    blocking = pd.DataFrame(
        [
            {
                "month_date": pd.Timestamp("2025-06-01"),
                "test_name": "signal",
                "protocol": "tls",
                "total_experiment_results": 10,
                "blocking_signal_count": 1,
                "dns_blocking_events": 0,
                "tcp_blocking_events": 0,
                "tls_blocking_events": 1,
                "http_blocking_events": 0,
                "extracted_at": SNAPSHOT,
            }
        ]
    )
    with patch.object(services.marts, "get_protocol_regimes", return_value=regimes), \
         patch.object(services.marts, "get_protocol_blocking_summary", return_value=blocking):
        at = AppTest.from_file(
            str(STREAMLIT_DIR / "pages/protocol_intelligence.py"),
            default_timeout=30,
        ).run()

    assert not at.exception
    assert at.title[0].value.endswith("Protocol Intelligence")
