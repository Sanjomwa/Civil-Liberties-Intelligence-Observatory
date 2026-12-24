import re

import pandas as pd
import streamlit as st

from core.state import init_state
from core.config import COUNTRY
from core.filters import render_sidebar
from core.theme import inject_css
from services.marts import get_asn_behavior
from components.trust import (
    attribution_footer,
    csv_download_button,
    render_trust_strip,
)
from components.labels import protocol_label


# ============================================================
# PAGE CONFIG
# ============================================================

inject_css()


# ============================================================
# INIT
# ============================================================

init_state()
render_sidebar(show_date_filter=False)


# ============================================================
# DATA
# ============================================================

df = get_asn_behavior()

if df.empty:
    st.warning("No ASN behavioral intelligence available.")
    st.stop()

latest = df.iloc[0]

# TD-189 (ADR-0020): display labels for the mart's score_band, which bands
# each network's blocking-signal rate against the same rate for the whole
# country. The bands describe measurements, not what an operator did.
# TD-190: the labels state the ratio; the stored values are unchanged.
SCORE_BAND_LABELS = {
    "HIGH": "5× the Kenya rate or more",
    "ELEVATED": "2–5× the Kenya rate",
    "MODERATE": "1–2× the Kenya rate",
    "LOW": "Below the Kenya rate",
    "INSUFFICIENT_EVIDENCE": "Not enough tests to say",
}

APP_NAMES = {"telegram": "Telegram", "whatsapp": "WhatsApp", "signal": "Signal"}


def score_band_label(value):
    return SCORE_BAND_LABELS.get(value, value)


def _share_text(share):
    """A 0-1 share as a percentage: one decimal below 10, none from 10 up."""
    percent = 100 * share
    return f"{percent:.1f}%" if round(percent, 1) < 10 else f"{percent:.0f}%"


# TD-190: app requests that failed and are not counted as blocking signals.
def _failed_text(row):
    requests = int(row["app_requests"])
    if requests == 0:
        return "No app tests on this network"
    return (
        f"{int(row['app_requests_failed_not_counted']):,} of {requests:,} "
        f"({_share_text(row['app_requests_failed_share'])})"
    )


def _failed_vs_kenya_text(row):
    if int(row["app_requests"]) == 0:
        return _failed_text(row)
    return (
        f"{_failed_text(row)}; all of Kenya: "
        f"{_share_text(row['country_app_requests_failed_share'])}"
    )


def _worst_week_text(row):
    if pd.isna(row["worst_week_app"]):
        return "No week had enough tests of one app"
    failed = int(row["worst_week_failed_not_counted"])
    if failed == 0:
        return "No uncounted failures in any week with enough tests"
    requests = int(row["worst_week_requests"])
    week = pd.Timestamp(row["worst_week_start_date"])
    app = APP_NAMES.get(row["worst_week_app"], row["worst_week_app"])
    return (
        f"{app}, week of {week.day} {week:%B %Y}: {failed:,} of "
        f"{requests:,} requests failed and weren't counted "
        f"({_share_text(failed / requests)})"
    )


def _rate_text(value):
    return "N/A" if pd.isna(value) else f"{value:.2f}"


def _vs_kenya_text(value):
    return "N/A" if pd.isna(value) else f"{value:.1f}× Kenya rate"


def _asn_sort_key(label):
    """Numeric ASN first; labels with no digits (e.g. 'Unknown ASN') last."""
    match = re.search(r"\d+", str(label))
    if match is None:
        return (1, 0, str(label))
    return (0, int(match.group()), str(label))


# Order the frame by ASN number so the table does not read as a ranking.
df = df.assign(_asn_order=df["display_asn"].map(_asn_sort_key))
df = df.sort_values("_asn_order", kind="stable").drop(columns="_asn_order")
df = df.reset_index(drop=True)


# ============================================================
# HEADER
# ============================================================

st.title("🛰️ Network Measurement Profiles (ASN)")

st.warning(
    "Figures on this page describe OONI measurements taken from probes on "
    "each network: how often those measurements carried a blocking signal. "
    "They do not show what a network operator did. Blocking seen from a "
    "network can come from upstream or transit networks, or from the "
    "destination service itself. The figures are experimental and have not "
    "been validated. Do not use these figures to name or accuse a network "
    "operator."
)

st.warning(
    "A low figure here doesn't mean a network was free of interference. CLIO "
    "counts a blocking signal only when a test shows a recognised sign, such "
    "as a forged DNS answer or a cut connection. Other failed requests, "
    "mostly timeouts, are not counted, because an outage, a fault at the "
    "service and a block can all look like that. They are shown separately "
    "below."
)

st.info("Lifetime figures (June 2023 – June 2025).")

st.caption(f"""
Measurement profiles for OONI probes on {COUNTRY} networks.

Each profile summarizes:

• blocking signals per 1,000 observations from probes on the network, compared with the same rate for all of Kenya
• how many requests failed without being counted as blocking signals, and the worst week for one app
• which protocol had the highest mean signal rate
• how much measurement coverage the network has (evidence reliability)

**ASN here is the network OONI probes measured from, not a confirmed
location of interference (TD-95).** These profiles reflect what was
observed as unreachable from probes on that network — not that the
named ASN itself performed the blocking, as opposed to upstream/transit
interference or a destination service's own geoblocking. See
Methodology & Statistical Guardrails for detail.
""")


render_trust_strip(
    reporting_version=latest["reporting_version"],
    snapshot_at=latest["snapshot_at"],
    max_date="Jun 2023 – Jun 2025 (lifetime)"
)

st.divider()


# ============================================================
# ASN FILTER
# ============================================================

asn = st.selectbox(
    "Select ASN",
    df["display_asn"].unique()
)

asn_df = df[df["display_asn"] == asn]
row = asn_df.iloc[0]


# ============================================================
# KPI ROW
# ============================================================

# TD-167 (2026-12-02): two metrics per row so long labels do not truncate.
c1, c2 = st.columns(2)

c1.metric(
    "Blocking signals per 1,000 observations (experimental)",
    _rate_text(row["blocking_signal_rate_per_1000"])
)

c2.metric(
    "Compared with Kenya",
    _vs_kenya_text(row["rate_vs_kenya"])
)

c3, c4 = st.columns(2)

c3.metric(
    "Blocking-signal rate against Kenya (experimental)",
    score_band_label(row["score_band"])
)

c4.metric(
    "Evidence reliability",
    f"{row['data_reliability_score']:.2f}"
)
c4.caption(
    "Evidence reliability (0–1) = 0.6 × the share of all dates on which this "
    "network has measurements + 0.4 × its average sample-quality score. Low "
    "values (for example 0.20) mean sparse coverage: treat the rate as weak "
    "evidence."
)

# TD-190: markdown rather than metrics, so the long values are not cut off.
f1, f2 = st.columns(2)

f1.markdown(
    "**Failed requests not counted as blocking**  \n"
    f"{_failed_vs_kenya_text(row)}"
)

f2.markdown(
    f"**Worst week for one app**  \n{_worst_week_text(row)}"
)

st.caption(
    "Web requests made by the Telegram, WhatsApp and Signal tests. CLIO "
    "doesn't count these failures as blocking signals and doesn't say what "
    "caused them. The worst week is chosen from weeks, starting on Saturday, "
    "with at least 20 tests of that app."
)

c5, _ = st.columns(2)

c5.metric(
    "Protocol with highest mean signal rate",
    protocol_label(row["dominant_protocol"])
)

st.caption(
    f"Kenya rate: {row['kenya_blocking_signal_rate_per_1000']:.3f} blocking "
    "signals per 1,000 observations (all networks pooled, including this one; "
    "TCP excluded)."
)

st.divider()


# Item 29 (2026-11-16): the per-ASN "Behavioral Signal Profile" chart
# (with "Blocking Signal Intensity") and the "Top ASN Behavioral Priority
# Ranking" chart were removed from public view: both put an ASN beside a
# blocking/censorship-evidence score.


# ADR-0020 (TD-189): the "Escalation Relationship Profile" chart (coupled
# and isolated escalation counts) was removed. Coupling correlated unsigned
# anomaly scores with no significance test, over overlapping windows, and
# paired protocols that share measurements. The coupling states stay in
# intelligence.protocol_relationships for reference but are not shown.


# Item 32 (2026-11-16): the "Network Intelligence Summary" card, which
# displayed the mart's auto-generated summary_insight sentences, was
# removed from public view (the sentences asserted blocking behavior the
# measurements do not establish). Since ADR-0020 the mart no longer has
# the column.


# ============================================================
# FULL TABLE
# ============================================================

st.subheader("ASN Measurement Table")

table_df = df[
    [
        "display_asn",
        "network_class",
        "dominant_protocol",
        "blocking_signal_rate_per_1000",
        "rate_vs_kenya",
        "score_band",
        "data_reliability_score",
    ]
].copy()
table_df["score_band"] = table_df["score_band"].map(score_band_label)
# TD-190: straight after the rate-against-Kenya column.
after_band = table_df.columns.get_loc("score_band") + 1
table_df.insert(
    after_band,
    "failed_requests_not_counted",
    df.apply(_failed_text, axis=1),
)
table_df.insert(
    after_band + 1,
    "worst_week_for_one_app",
    df.apply(_worst_week_text, axis=1),
)
table_df["dominant_protocol"] = table_df["dominant_protocol"].map(protocol_label)
table_df["rate_vs_kenya"] = table_df["rate_vs_kenya"].map(_vs_kenya_text)

st.caption(
    "Sorted by ASN number. Click a column header to sort by another column; "
    "the order is not a ranking of networks."
)

st.dataframe(
    table_df,
    use_container_width=True,
    hide_index=True,
    column_config={
        "display_asn": "ASN",
        "network_class": "Network class",
        "dominant_protocol": "Protocol with highest mean signal rate",
        "blocking_signal_rate_per_1000": st.column_config.NumberColumn(
            "Blocking signals per 1,000 observations", format="%.2f"
        ),
        "rate_vs_kenya": "Compared with Kenya",
        "score_band": "Blocking-signal rate against Kenya",
        "failed_requests_not_counted": "Failed requests not counted",
        "worst_week_for_one_app": st.column_config.TextColumn(
            # Pixels: "large" cut the text before "weren't counted".
            "Worst week for one app", width=640
        ),
        "data_reliability_score": "Evidence reliability",
    },
)

csv_download_button(
    table_df,
    title="CLIO ASN measurement table (lifetime, June 2023 – June 2025)",
    slug="asn_measurement_table",
    key="csv_asn_table",
    snapshot_at=latest["snapshot_at"],
    range_text="June 2023 – June 2025 (lifetime)",
)

st.divider()

attribution_footer(["OONI"], snapshot_at=latest["snapshot_at"])
