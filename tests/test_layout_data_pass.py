"""2026-12-21: layout and existing-data pass (weekly chart, shift-day list,
CSV downloads, per-app rate view, ASN ordering). Offline: stub frames, no
BigQuery.
"""
import base64
import io
import json
import sys
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
from streamlit.testing.v1 import AppTest

REPO_ROOT = Path(__file__).resolve().parent.parent
STREAMLIT_DIR = REPO_ROOT / "streamlit"
sys.path.insert(0, str(STREAMLIT_DIR))

import services.marts  # noqa: E402
from components.trust import csv_with_attribution  # noqa: E402

sys.path.insert(0, str(REPO_ROOT / "tests"))
from test_protocol_page_range import _stub as _regime_stub  # noqa: E402


# ---------------------------------------------------------------- CSV helper

def test_csv_helper_header_and_round_trip():
    frame = pd.DataFrame({"a": [1, 2], "b": ["x", "y,z"]})
    data = csv_with_attribution(frame, "A title", snapshot_at="2026-12-20")

    lines = data.decode("utf-8").splitlines()
    assert all(line.startswith("#") for line in lines[:4])
    assert not lines[4].startswith("#")
    assert lines[0] == "# A title"
    assert "CC BY-NC-SA 4.0" in lines[1]
    assert "Non-commercial use only." in lines[2]
    assert "Snapshot: 2026-12-20; range: full history; downloaded: " in lines[3]

    back = pd.read_csv(io.BytesIO(data), comment="#")
    pd.testing.assert_frame_equal(back, frame)


def test_csv_helper_defaults_when_snapshot_missing():
    data = csv_with_attribution(pd.DataFrame({"a": [1]}), "T")
    assert "Snapshot: not recorded;" in data.decode("utf-8").splitlines()[3]


# ------------------------------------------------------------- weekly page

def _weekly_stub(apps=("dnscheck", "telegram")):
    rows = []
    for app in apps:
        for i, week in enumerate(pd.date_range("2025-05-03", periods=4, freq="7D")):
            rows.append({
                "week_start_date": week,
                "test_name": app,
                "anomalous_rate": 0.01 * (i + 1),
                "anomalous_count": i + 1,
                "anomalous_total_scored": 100,
                "blocked_count": 2 * (i + 1),
                "blocked_total_observations": 100,
                "anomalous_zscore_12w": 0.0,
                "anomalous_sparse_baseline_flag": False,
                "anomalous_low_sample_flag": app == "telegram" and i == 1,
                "blocked_rate": 0.02 * (i + 1),
                "blocked_zscore_12w": 0.0,
                "blocked_sparse_baseline_flag": False,
                "blocked_low_sample_flag": False,
                "feature_version": "f1",
                "computed_at": pd.Timestamp("2026-12-20 00:00:00"),
            })
    return pd.DataFrame(rows)


def _weekly_run(frame):
    with patch.object(services.marts, "get_ooni_weekly_signals", return_value=frame):
        return AppTest.from_file(
            str(STREAMLIT_DIR / "pages/national_stress_observatory.py"),
            default_timeout=30,
        ).run()


def _weekly_fig(at):
    return json.loads(at.get("plotly_chart")[0].proto.spec)


def test_weekly_page_defaults_to_telegram_with_two_panels_and_flags():
    at = _weekly_run(_weekly_stub())
    assert not at.exception
    assert at.selectbox(key="weekly_signal_protocol").value == "telegram"

    fig = _weekly_fig(at)
    layout = fig["layout"]
    assert "yaxis" in layout and "yaxis2" in layout
    assert layout["yaxis"]["tickformatstops"]
    assert layout["yaxis2"]["tickformatstops"]

    flagged = [t for t in fig["data"] if t.get("mode") == "markers"]
    assert len(flagged) == 2
    assert sum(1 for t in flagged if t.get("showlegend", True)) == 1
    # Telegram's only flagged week is on the anomalous panel.
    assert len(flagged[0]["x"]) == 1
    assert len(flagged[1]["x"]) == 0
    # The days of the week and the counts, as one preformatted string.
    line = next(t for t in fig["data"] if t.get("mode") != "markers")
    assert line["customdata"][0] == "3–9 May 2025: 1.00%, 1 of 100 tests"

    assert any("kept apart on purpose" in m.value for m in at.markdown)
    assert any(
        c.value.startswith("Of 4 weeks shown for telegram, 1 is marked with a "
                           "grey circle")
        for c in at.caption
    )
    assert any(c.value.startswith("\nReporting:") or "Features: f1" in c.value
               for c in at.caption)


def test_weekly_page_defaults_to_first_app_without_telegram():
    at = _weekly_run(_weekly_stub(apps=("signal", "whatsapp")))
    assert not at.exception
    assert at.selectbox(key="weekly_signal_protocol").value == "signal"


def test_weekly_page_handles_missing_feature_version():
    frame = _weekly_stub()
    frame["feature_version"] = pd.NA
    at = _weekly_run(frame)
    assert not at.exception


# ----------------------------------------------------- protocol intelligence

def _per_app_stub():
    rows = []
    for month in ("2025-05-01", "2025-06-01"):
        rows.append({
            "month_date": pd.Timestamp(month),
            "test_name": "telegram",
            "protocol": "http",
            "total_experiment_results": 100,
            "blocking_signal_count": 10 if month == "2025-05-01" else 0,
            "dns_blocking_events": 0,
            "tcp_blocking_events": 0,
            "tls_blocking_events": 0,
            "http_blocking_events": 10 if month == "2025-05-01" else 0,
            "blocking_signal_rate": 0.1 if month == "2025-05-01" else 0.0,
            "extracted_at": pd.Timestamp("2026-12-16 17:05:00"),
        })
    return pd.DataFrame(rows)


def _protocol_run(at=None):
    if at is None:
        at = AppTest.from_file(
            str(STREAMLIT_DIR / "pages/protocol_intelligence.py"),
            default_timeout=30,
        )
    with patch.object(
        services.marts, "get_protocol_regimes", return_value=_regime_stub()
    ), patch.object(
        services.marts, "get_protocol_blocking_summary", return_value=_per_app_stub()
    ):
        return at.run()


def test_which_days_table_lists_escalated_rows():
    at = _protocol_run()
    assert not at.exception
    table = at.dataframe[0].value
    # Stub: http SEVERE_ELEVATION (D1) and SINGLE_NETWORK_ANOMALY (D2), tls
    # SINGLE_NETWORK_ANOMALY (D3).
    assert list(table["protocol"]) == ["http", "http", "tls"]
    assert list(table["protocol_state"]) == [
        "SEVERE_ELEVATION",
        "SINGLE_NETWORK_ANOMALY",
        "SINGLE_NETWORK_ANOMALY",
    ]
    assert list(table.columns) == [
        "date_key", "protocol", "protocol_state", "escalation_level",
        "escalated_networks", "measured_networks", "protocol_stress_score",
        "confidence_level",
    ]
    assert list(table["date_key"]) == sorted(table["date_key"])


def test_per_app_chart_rate_view_is_a_share():
    at = _protocol_run()
    assert not at.exception
    assert at.radio(key="per_app_measure").value == "Blocking signals (count)"

    at.radio(key="per_app_measure").set_value("Blocking-signal rate")
    at = _protocol_run(at)
    assert not at.exception

    charts = [c for c in at.get("plotly_chart")]
    fig = json.loads(charts[-1].proto.spec)
    bars = [t for t in fig["data"] if t["type"] == "bar"]
    ys = []
    for t in bars:
        y = t["y"]
        if isinstance(y, dict):  # Plotly's base64-encoded numeric array
            y = np.frombuffer(
                base64.b64decode(y["bdata"]), dtype=np.dtype(y["dtype"])
            ).tolist()
        ys.extend(y)
    assert ys and all(0.0 <= y <= 1.0 for y in ys)
    # Summed numerator over summed denominator: 10 / 200, not the mean of
    # the monthly rates' own sums.
    assert ys == [0.05]
    assert any("The table gives the number of checks." in i.value
               for i in at.info)
    assert any("has no version labels" in c.value for c in at.caption)


# ----------------------------------------------------------------- ASN page

def test_asn_table_is_ordered_by_asn_number():
    base = {
        "observations_non_tcp": 5000,
        "blocking_signals_non_tcp": 5,
        "blocking_signals_dnscheck": 2,
        "blocking_signals_app_tests": 3,
        "country_blocking_signals_dnscheck": 8,
        "country_blocking_signals_non_tcp": 10,
        "observed_days_non_tcp": 90,
        "dominant_protocol": "tls",
        "blocking_signal_rate_per_1000": 1.0,
        "kenya_blocking_signal_rate_per_1000": 1.0,
        "rate_vs_kenya": 1.0,
        "score_band": "MODERATE",
        "data_reliability_score": 0.5,
        "app_requests": 100,
        "app_requests_failed_not_counted": 3,
        "app_requests_failed_share": 0.03,
        "country_app_requests_failed_share": 0.02,
        "worst_week_app": "telegram",
        "worst_week_start_date": pd.Timestamp("2024-11-16"),
        "worst_week_requests": 40,
        "worst_week_failed_not_counted": 2,
        "reporting_version": "v10",
        "snapshot_at": pd.Timestamp("2026-12-20"),
    }
    # Rate order would be 9999, 33771, unknown, 64500; ASN order differs.
    rows = [
        {**base, "asn": "9999", "display_asn": "AS9999",
         "blocking_signal_rate_per_1000": 9.0},
        {**base, "asn": "33771", "display_asn": "AS33771",
         "blocking_signal_rate_per_1000": 8.0},
        {**base, "asn": "unknown", "display_asn": "Unknown ASN",
         "blocking_signal_rate_per_1000": 7.0},
        {**base, "asn": "64500", "display_asn": "AS64500",
         "blocking_signal_rate_per_1000": 6.0},
    ]
    with patch.object(
        services.marts, "get_asn_behavior", return_value=pd.DataFrame(rows)
    ):
        at = AppTest.from_file(
            str(STREAMLIT_DIR / "pages/asn_behavioral_intelligence.py"),
            default_timeout=30,
        ).run()

    assert not at.exception
    assert list(at.dataframe[0].value["display_asn"]) == [
        "AS9999", "AS33771", "AS64500", "Unknown ASN",
    ]
    assert at.selectbox[0].options == [
        "AS9999", "AS33771", "AS64500", "Unknown ASN",
    ]
    assert any("not a ranking of networks" in c.value for c in at.caption)


# ------------------------------------------- display polish (2026-12-21)

def test_weekly_legend_is_horizontal_and_axis_titles_are_short():
    at = _weekly_run(_weekly_stub())
    assert not at.exception
    fig = _weekly_fig(at)
    layout = fig["layout"]
    # Package C (2026-12-21): legend below the plot, short trace names.
    assert layout["legend"]["orientation"] == "h"
    assert layout["legend"]["yanchor"] == "top"
    assert layout["legend"]["y"] < 0
    assert layout["legend"]["xanchor"] == "left"
    assert layout["legend"]["x"] == 0
    assert layout["margin"]["t"] <= 60
    assert layout["margin"]["b"] >= 100
    shown = [t["name"] for t in fig["data"] if t.get("showlegend", True)]
    assert shown == ["Anomalous rate", "Flagged week", "Blocked rate"]
    assert layout["yaxis"]["title"]["text"] == "Anomalous rate"
    assert layout["yaxis2"]["title"]["text"] == "Blocked rate"
    assert any(
        "**Anomalous rate:** the share of tests" in m.value
        and "**Blocked rate:** the share of single checks" in m.value
        for m in at.markdown
    )


def test_protocol_kpi_labels_render_in_two_wide_rows():
    at = _protocol_run()
    assert not at.exception
    labels = [m.label for m in at.metric]
    assert labels[:4] == [
        "Shift days (one per date and protocol)",
        "Single-network days (one per date and protocol)",
        "Protocols monitored in range",
        "Peak stress in range",
    ]
    assert labels[6:10] == [
        "Protocol-level shift days",
        "Single-network anomaly days",
        "Normal days",
        "Insufficient-data days",
    ]
    # No four-wide column row (weight 0.25): every KPI row is two wide.
    assert all(c.proto.weight >= 0.33 for c in at.columns)


def test_which_days_dates_have_no_time_part():
    from datetime import date, datetime

    at = _protocol_run()
    assert not at.exception
    values = list(at.dataframe[0].value["date_key"])
    assert values
    assert all(type(v) is date and not isinstance(v, datetime) for v in values)


def test_per_app_info_text_depends_on_the_radio():
    at = _protocol_run()
    assert any("A taller bar can simply mean more tests" in i.value for i in at.info)

    at.radio(key="per_app_measure").set_value("Blocking-signal rate")
    at = _protocol_run(at)
    assert not at.exception
    info = [i.value for i in at.info if "what a probe in Kenya saw" in i.value]
    assert len(info) == 1
    # In the rate view a bar is a share, which more tests don't make taller.
    assert "taller bar" not in info[0]
    assert info[0].startswith("A bar shows the share of single checks")
