# pages/national_stress_observatory.py

import streamlit as st
import plotly.graph_objects as go

from core.config import COUNTRY
from core.state import init_state
from core.filters import render_sidebar
from core.theme import (
    apply_layout,
    inject_css,
)

from services.marts import get_ooni_weekly_signals

from components.trust import attribution_footer


# ============================================================
# PAGE CONFIG
# ============================================================

inject_css()


# ============================================================
# INIT
# ============================================================

init_state()
render_sidebar()


st.title("Weekly Signal by App")

st.caption(f"OONI weekly network-measurement signal for {COUNTRY}")

st.divider()


# ============================================================
# OONI WEEKLY SIGNAL (TD-97)
# ============================================================

st.subheader("OONI Weekly Signal")

st.markdown("""
Two independently-tracked OONI weekly series -- `anomalous_rate` (CLIO's
per-measurement verdict in OONI's vocabulary (ANOMALOUS), `int.ooni_measurement_verdicts`) and
`blocked_rate` (this pipeline's narrower BLOCKED classification,
`int.ooni_experiment_results`) -- per app test (`test_name`, e.g.
telegram, whatsapp, signal), at a Saturday-anchored weekly grain. Deliberately never merged into one score (ADR-0011): the
two series can and do disagree, and are shown side by side rather than
blended.
""")

weekly_df = get_ooni_weekly_signals(
    st.session_state.start_date,
    st.session_state.end_date
)

if weekly_df.empty:
    st.info(
        "No OONI weekly signal data available for this date range."
    )
else:
    weekly_protocol = st.selectbox(
        "Select app test for the weekly signal chart",
        sorted(weekly_df["test_name"].dropna().unique()),
        key="weekly_signal_protocol",
    )

    wp_df = weekly_df[
        weekly_df["test_name"] == weekly_protocol
    ].sort_values("week_start_date")

    fig_weekly = go.Figure()

    fig_weekly.add_trace(go.Scatter(
        x=wp_df["week_start_date"],
        y=wp_df["anomalous_rate"],
        name="Anomalous rate (CLIO verdict, OONI vocabulary)",
        line=dict(color="#5B8DEF", width=2),
    ))

    fig_weekly.add_trace(go.Scatter(
        x=wp_df["week_start_date"],
        y=wp_df["blocked_rate"],
        name="Blocked rate (BLOCKED classification)",
        line=dict(color="#E8593C", width=2, dash="dash"),
    ))

    apply_layout(
        fig_weekly,
        f"{weekly_protocol}: OONI Weekly Signal"
    )

    fig_weekly.update_layout(
        yaxis_title="Rate",
        xaxis_title="Week starting"
    )

    st.plotly_chart(
        fig_weekly,
        use_container_width=True
    )

    st.caption(
        "`anomalous_rate` is CLIO's per-measurement verdict in OONI's "
        "vocabulary (ANOMALOUS) over all scored measurements of the test, "
        "including FAILED ones (only dnscheck and psiphon have any). It "
        "differs from OONI's own verdict for Psiphon (failed bootstraps are "
        "recorded as FAILED, so Psiphon's anomalous rate is 0) and Telegram "
        "(flagged only when every endpoint failed; OONI flags about 0.8% more "
        "measurements). `blocked_rate` is BLOCKED observations over every "
        "observation of the test across all protocol layers, so for Telegram "
        "a large share of the denominator is ordinary HTTP responses. Rule "
        "change (made 16 December 2026, applied to every week shown): a "
        "connection reset on a plain http:// request now counts as BLOCKED. "
        "This raised Telegram's blocked counts across 2023–2025. See "
        "Methodology → Corrections and rule changes. The two series use "
        "different units and are not comparable on the same scale. Each "
        "point covers the seven days starting on the Saturday shown."
    )

    _n_weeks = len(wp_df)
    _sparse_weeks = int(
        (
            wp_df["anomalous_sparse_baseline_flag"].fillna(False)
            | wp_df["blocked_sparse_baseline_flag"].fillna(False)
            | wp_df["anomalous_low_sample_flag"].fillna(False)
            | wp_df["blocked_low_sample_flag"].fillna(False)
        ).sum()
    )

    st.caption(
        f"Of {_n_weeks} weeks shown for {weekly_protocol}, {_sparse_weeks} "
        "are flagged sparse-baseline or low-sample on at least one series "
        "(`*_sparse_baseline_flag`/`*_low_sample_flag`, "
        "features.ooni_weekly_signals) -- shown as-is, not hidden or "
        "smoothed over."
    )

st.divider()

attribution_footer(["OONI"])
