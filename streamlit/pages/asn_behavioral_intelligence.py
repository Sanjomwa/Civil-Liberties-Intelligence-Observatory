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
# country (asn_behavior_profile_mart.sql v8). The bands describe
# measurements, not what an operator did.
SCORE_BAND_LABELS = {
    "HIGH": "High (5× Kenya rate or more)",
    "ELEVATED": "Above average (2–5× Kenya rate)",
    "MODERATE": "Moderate (1–2× Kenya rate)",
    "LOW": "Low (below Kenya rate)",
    "INSUFFICIENT_EVIDENCE": "Insufficient evidence",
}


def score_band_label(value):
    return SCORE_BAND_LABELS.get(value, value)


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

st.info("Lifetime figures (June 2023 – June 2025).")

st.caption(f"""
Measurement profiles for OONI probes on {COUNTRY} networks.

Each profile summarizes:

• blocking signals per 1,000 observations from probes on the network, compared with the same rate for all of Kenya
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
    "Rate band (experimental)",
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
        "score_band": "Rate band",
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
