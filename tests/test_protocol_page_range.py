"""2026-12-20: the Protocol Intelligence page summarises the selected range.

Offline render of streamlit/pages/protocol_intelligence.py with a stub mart
frame (no BigQuery). Checks the range KPIs, the peak caption, the ranking and
the Day view (default day and a chosen day).
"""
import sys
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

REPO_ROOT = Path(__file__).resolve().parent.parent
STREAMLIT_DIR = REPO_ROOT / "streamlit"
sys.path.insert(0, str(STREAMLIT_DIR))

import services.marts  # noqa: E402

D1, D2, D3 = date(2025, 6, 1), date(2025, 6, 2), date(2025, 6, 3)


def _row(day, protocol, state, stress, escalation=None, escalated=0, measured=5):
    return {
        "date_key": pd.Timestamp(day),
        "protocol": protocol,
        "protocol_stress_score": stress,
        "protocol_state": state,
        "escalation_level": escalation,
        "state_driving_family": "dns" if protocol == "dns" else "messaging",
        "escalated_networks": escalated,
        "measured_networks": measured,
        "trend_state": "NORMAL",
        "anomaly_score": 0.0 if stress is not None else None,
        "confidence_level": "HIGH",
        "regime_confidence": 0.5,
        "severe_obs_share": 0.0,
        "elevated_obs_share": 0.0,
        "insufficient_obs_share": 0.0,
        "sample_quality_score": 0.9,
        "measurement_volume": 100,
        "observation_volume": 100,
        "reporting_version": "v9",
        "feature_version": "f1",
        "intelligence_version": "i1",
        "snapshot_at": pd.Timestamp("2026-12-20 00:00:00"),
    }


def _stub():
    rows = []
    for day in (D1, D2, D3):
        rows.append(_row(day, "dns", "NORMAL_RANGE", 0.0))
        rows.append(_row(day, "tcp", "NO_BLOCKING_STATE_MEASURABLE", None))
        http = {
            D1: ("SEVERE_ELEVATION", 80.0, "SEVERE", 3),
            D2: ("SINGLE_NETWORK_ANOMALY", 100.0, "SEVERE", 1),
            D3: ("NORMAL_RANGE", 0.0, None, 0),
        }[day]
        rows.append(_row(day, "http", http[0], http[1], http[2], http[3]))
        tls = (
            ("SINGLE_NETWORK_ANOMALY", 100.0, "SEVERE", 1)
            if day == D3
            else ("NORMAL_RANGE", 0.0, None, 0)
        )
        rows.append(_row(day, "tls", tls[0], tls[1], tls[2], tls[3]))
    return pd.DataFrame(rows)


def _run(at=None):
    if at is None:
        at = AppTest.from_file(
            str(STREAMLIT_DIR / "pages/protocol_intelligence.py"),
            default_timeout=30,
        )
    with patch.object(
        services.marts, "get_protocol_regimes", return_value=_stub()
    ), patch.object(
        services.marts, "get_protocol_blocking_summary", return_value=pd.DataFrame()
    ):
        return at.run()


def _metrics(at):
    """Label -> value; the first metric with a label wins.

    "Peak stress in range" appears twice (KPI row, then the selected
    protocol's block), and the KPI row comes first.
    """
    out = {}
    for m in at.metric:
        out.setdefault(m.label, m.value)
    return out


def test_range_kpis_ranking_and_day_view_default():
    at = _run()
    assert not at.exception

    metrics = _metrics(at)
    kpi_labels = list(metrics)[:4]
    assert kpi_labels == [
        "Shift days (one per date and protocol)",
        "Single-network days (one per date and protocol)",
        "Protocols monitored in range",
        "Peak stress in range",
    ]
    assert not any(any(ch.isdigit() for ch in label) for label in kpi_labels)
    assert metrics["Protocols monitored in range"] == "4"
    assert metrics["Shift days (one per date and protocol)"] == "1"
    assert metrics["Single-network days (one per date and protocol)"] == "2"
    assert metrics["Peak stress in range"] == "100.00"

    captions = [c.value for c in at.caption]
    assert "They fall on 1 and 2 different dates." in captions
    # http and tls both reach 100: the tie is said, not hidden (TD-192).
    assert (
        "Peak stress 100.00, reached on 2 protocol-days. The first: http on "
        "02 Jun 2025."
    ) in captions

    # [0] is the "Which days?" table, [1] the Day view table.
    ranking = at.dataframe[2].value
    assert ranking.iloc[0]["protocol"] == "http"
    assert ranking.iloc[0]["escalated_days"] == 2
    assert ranking.iloc[1]["protocol"] == "tls"

    assert f"Stress on {D3:%d %b %Y}" in metrics
    assert f"All protocols on {D3:%d %b %Y}" in captions


def test_day_view_follows_chosen_day():
    at = _run()
    at.selectbox[0].select("http")
    at = _run(at)
    at.date_input(key="inspect_day_box").set_value(D1)
    at = _run(at)
    assert not at.exception

    metrics = _metrics(at)
    assert metrics[f"Stress on {D1:%d %b %Y}"] == "80.00"
    # [0] is the "Which days?" table; the Day view table follows it.
    assert len(at.dataframe[1].value) == 4
    assert any(f"All protocols on {D1:%d %b %Y}" == c.value for c in at.caption)
