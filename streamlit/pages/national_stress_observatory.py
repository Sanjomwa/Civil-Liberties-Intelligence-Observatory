# pages/national_stress_observatory.py

import pandas as pd
import streamlit as st
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from core.config import COUNTRY
from core.state import init_state
from core.filters import render_sidebar
from core.theme import (
    apply_layout,
    inject_css,
)

from services.marts import get_ooni_weekly_signals

from components.trust import (
    attribution_footer,
    csv_download_button,
    render_trust_strip,
)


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

weekly_df = get_ooni_weekly_signals(
    st.session_state.start_date,
    st.session_state.end_date
)


def _version_or_none(value):
    # feature_version is nullable in the mart contract; the trust strip's
    # `or` test would raise on pd.NA and print "nan" for NaN.
    return None if pd.isna(value) else value


_weekly_snapshot = None

if not weekly_df.empty:
    _weekly_snapshot = weekly_df["computed_at"].max()
    render_trust_strip(
        feature_version=_version_or_none(weekly_df["feature_version"].iloc[0]),
        snapshot_at=_weekly_snapshot,
        max_date=weekly_df["week_start_date"].max(),
    )

st.markdown("""
Two weekly series per app test (Telegram, WhatsApp, Signal and others), kept separate and never merged into one score (ADR-0011): the **anomalous rate** is CLIO's per-measurement verdict, in OONI's vocabulary, from `int.ooni_measurement_verdicts`; the **blocked rate** is this pipeline's narrower BLOCKED classification from `int.ooni_experiment_results`. The two can and do disagree. Each week starts on a Saturday.
""")

if weekly_df.empty:
    st.info(
        "No OONI weekly signal data available for this date range."
    )
else:
    _weekly_options = sorted(weekly_df["test_name"].dropna().unique())

    weekly_protocol = st.selectbox(
        "Select app test for the weekly signal chart",
        _weekly_options,
        index=(
            _weekly_options.index("telegram")
            if "telegram" in _weekly_options
            else 0
        ),
        key="weekly_signal_protocol",
    )

    wp_df = weekly_df[
        weekly_df["test_name"] == weekly_protocol
    ].sort_values("week_start_date")

    fig_weekly = make_subplots(
        rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.08
    )

    _week_start = pd.to_datetime(wp_df["week_start_date"])
    _week_end_text = (_week_start + pd.Timedelta(days=6)).dt.strftime("%d %b %Y")

    _hover = (
        "Week %{x|%d %b %Y} – %{customdata}: %{y:.2%}<extra></extra>"
    )

    _panels = [
        (
            1, "anomalous_rate", "Anomalous rate (CLIO verdict, OONI vocabulary)",
            dict(color="#5B8DEF", width=2),
            ["anomalous_sparse_baseline_flag", "anomalous_low_sample_flag"],
        ),
        (
            2, "blocked_rate", "Blocked rate (BLOCKED classification)",
            dict(color="#E8593C", width=2),
            ["blocked_sparse_baseline_flag", "blocked_low_sample_flag"],
        ),
    ]

    for _row, _col, _name, _line, _flag_cols in _panels:
        fig_weekly.add_trace(
            go.Scatter(
                x=wp_df["week_start_date"],
                y=wp_df[_col],
                name=_name,
                line=_line,
                customdata=_week_end_text,
                hovertemplate=_hover,
            ),
            row=_row, col=1,
        )

        _flagged = (
            wp_df[_flag_cols[0]].fillna(False).astype(bool)
            | wp_df[_flag_cols[1]].fillna(False).astype(bool)
        )
        _flag_df = wp_df[_flagged]

        fig_weekly.add_trace(
            go.Scatter(
                x=_flag_df["week_start_date"],
                y=_flag_df[_col],
                mode="markers",
                name="Flagged week (sparse baseline or low sample)",
                legendgroup="flagged_week",
                showlegend=(_row == 1),
                marker=dict(
                    symbol="circle-open", size=9, color="#9AA0A6",
                    line=dict(width=1.5, color="#9AA0A6"),
                ),
                customdata=_week_end_text[_flagged],
                hovertemplate=_hover,
            ),
            row=_row, col=1,
        )

    apply_layout(
        fig_weekly,
        f"{weekly_protocol}: OONI Weekly Signal"
    )

    # Horizontal legend above the plot so it does not squeeze the panels;
    # top margin leaves room for the title and the legend line.
    fig_weekly.update_layout(
        height=560,
        margin=dict(l=40, r=40, t=110, b=40),
        legend=dict(
            orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0,
        ),
    )
    fig_weekly.update_yaxes(
        title_text="Anomalous rate", tickformat=".1%", row=1, col=1,
    )
    fig_weekly.update_yaxes(
        title_text="Blocked rate", tickformat=".1%", row=2, col=1,
    )
    fig_weekly.update_xaxes(
        title_text="Week starting (Saturday)", row=2, col=1
    )

    st.plotly_chart(
        fig_weekly,
        use_container_width=True
    )

    st.caption(
        "Top panel: anomalous rate, the share of scored measurements. "
        "Bottom panel: blocked rate, the share of all observations across "
        "protocol layers. "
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
        "different units, so they are drawn on separate panels. Each "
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
        "smoothed over. Flagged weeks are marked with open grey circles."
    )

    _csv_df = wp_df.copy()
    _csv_df["week_end_date"] = (
        pd.to_datetime(_csv_df["week_start_date"]) + pd.Timedelta(days=6)
    ).dt.date
    _csv_df["week_start_date"] = pd.to_datetime(_csv_df["week_start_date"]).dt.date
    csv_download_button(
        _csv_df[[
            "week_start_date",
            "week_end_date",
            "test_name",
            "anomalous_rate",
            "blocked_rate",
            "anomalous_sparse_baseline_flag",
            "anomalous_low_sample_flag",
            "blocked_sparse_baseline_flag",
            "blocked_low_sample_flag",
        ]],
        title=f"CLIO weekly signal by app: {weekly_protocol}",
        slug=f"weekly_signal_{weekly_protocol}",
        key="csv_weekly_signal",
        snapshot_at=_weekly_snapshot,
        range_text=(
            f"{pd.Timestamp(wp_df['week_start_date'].min()):%Y-%m-%d} to "
            f"{pd.Timestamp(wp_df['week_start_date'].max()):%Y-%m-%d}"
        ),
    )

st.divider()

attribution_footer(["OONI"], snapshot_at=_weekly_snapshot)
