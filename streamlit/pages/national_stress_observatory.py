# pages/national_stress_observatory.py

import pandas as pd
import streamlit as st
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from core.config import COUNTRY
from core.state import init_state
from core.filters import range_is_valid, render_sidebar
from core.periods import covers_note, day_span, week_days
from core.theme import (
    apply_layout,
    inject_css,
)

from services.bq import DataUnavailable
from services.marts import get_ooni_weekly_signals

from components.charts import percent_axis, whole_weeks, without_neighbours
from components.status import render_data_unavailable, render_no_data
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

# TD-192: before any chart, what a failed test does and doesn't show.
st.warning(
    f"These charts show how often OONI's tests of an app failed in {COUNTRY}, "
    "from June 2023 to June 2025. A failed test isn't proof that the app was "
    "blocked: a network fault, a fault at the service and a block can look "
    "the same. The tests don't show who caused a failure. When we don't say "
    "that an app was blocked, that is a limit of this evidence, not a sign "
    "that nothing was blocked."
)

st.divider()


# ============================================================
# OONI WEEKLY SIGNAL (TD-97)
# ============================================================

st.subheader("OONI Weekly Signal")


def _version_or_none(value):
    # feature_version is nullable in the mart contract; the trust strip's
    # `or` test would raise on pd.NA and print "nan" for NaN.
    return None if pd.isna(value) else value


def _hover_text(frame, rate, count, total, unit):
    """'16–22 November 2024: 75.23%, 562 of 747 tests' for each week."""
    texts = []
    for _, week in frame.iterrows():
        if pd.isna(week[rate]):
            texts.append("")
            continue
        days = day_span(*week_days(week["week_start_date"]))
        texts.append(
            f"{days}: {week[rate]:.2%}, "
            f"{int(week[count]):,} of {int(week[total]):,} {unit}"
        )
    return texts


def _weekly_chart(weeks, app):
    """The two panels, and how many weeks carry a grey circle."""
    fig = make_subplots(
        rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.08
    )
    # A missing week is an empty row, so the line breaks there.
    drawn = whole_weeks(weeks)
    circled = set()

    panels = [
        (1, "anomalous", "Anomalous rate", "#5B8DEF",
         "anomalous_count", "anomalous_total_scored", "tests"),
        (2, "blocked", "Blocked rate", "#E8593C",
         "blocked_count", "blocked_total_observations", "checks"),
    ]

    for row, series, name, color, count, total, unit in panels:
        rate = f"{series}_rate"
        alone = without_neighbours(drawn[rate])
        fig.add_trace(
            go.Scatter(
                x=drawn["week_start_date"],
                y=drawn[rate],
                name=name,
                mode="lines+markers",
                line=dict(color=color, width=2),
                # A line needs two points: a week on its own is a dot.
                marker=dict(size=[7 if dot else 0 for dot in alone], color=color),
                connectgaps=False,
                customdata=_hover_text(drawn, rate, count, total, unit),
                hovertemplate="%{customdata}<extra></extra>",
            ),
            row=row, col=1,
        )

        flagged = weeks[
            weeks[rate].notna()
            & (
                weeks[f"{series}_sparse_baseline_flag"].fillna(False).astype(bool)
                | weeks[f"{series}_low_sample_flag"].fillna(False).astype(bool)
            )
        ]
        circled |= set(flagged["week_start_date"])
        fig.add_trace(
            go.Scatter(
                x=flagged["week_start_date"],
                y=flagged[rate],
                mode="markers",
                name="Flagged week",
                legendgroup="flagged_week",
                showlegend=(row == 1),
                marker=dict(
                    symbol="circle-open", size=9, color="#9AA0A6",
                    line=dict(width=1.5, color="#9AA0A6"),
                ),
                # The line's own hover text already covers this week.
                hoverinfo="skip",
            ),
            row=row, col=1,
        )
        fig.update_yaxes(title_text=name, **percent_axis(), row=row, col=1)

    apply_layout(fig, f"{app}: OONI Weekly Signal")

    # Horizontal legend below the plot, under the x-axis title, so it
    # neither squeezes the panels nor wraps over the chart title.
    fig.update_layout(
        height=560,
        margin=dict(l=40, r=40, t=60, b=100),
        legend=dict(
            orientation="h", yanchor="top", y=-0.15, xanchor="left", x=0,
        ),
    )
    fig.update_xaxes(title_text="Week starting (Saturday)", row=2, col=1)
    # A dot on the 0% line is drawn whole, not cut off at the axis.
    fig.update_traces(cliponaxis=False)
    if len(drawn) <= 6:
        # So few weeks that Plotly would label hours, or milliseconds for one.
        week_starts = drawn["week_start_date"]
        fig.update_xaxes(
            tickvals=week_starts,
            tickformat="%-d %b %Y",
            range=[
                week_starts.min() - pd.Timedelta(days=4),
                week_starts.max() + pd.Timedelta(days=4),
            ],
        )
    return fig, len(circled)


weekly_df = None

if range_is_valid():
    try:
        weekly_df = get_ooni_weekly_signals(
            st.session_state.start_date,
            st.session_state.end_date
        )
    except DataUnavailable:
        render_data_unavailable()

_weekly_snapshot = None

if weekly_df is not None and not weekly_df.empty:
    _weekly_snapshot = weekly_df["computed_at"].max()
    render_trust_strip(
        feature_version=_version_or_none(weekly_df["feature_version"].iloc[0]),
        snapshot_at=_weekly_snapshot,
        max_date=week_days(weekly_df["week_start_date"].max())[1],
    )

st.markdown(
    "Two figures for each app, kept apart on purpose. **Anomalous rate:** the "
    "share of tests in which something important failed. **Blocked rate:** the "
    "share of single checks (a name lookup, a connection, a web request) that "
    "failed with a recognised sign of interference, such as a connection that "
    "was cut. Timeouts aren't counted there. The two can differ a lot. Weeks "
    "start on Saturday."
)

if weekly_df is not None and weekly_df.empty:
    render_no_data()
elif weekly_df is not None:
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

    _first_day = week_days(wp_df["week_start_date"].min())[0]
    _last_day = week_days(wp_df["week_start_date"].max())[1]
    _covers = covers_note(
        "This chart",
        _first_day,
        _last_day,
        st.session_state.start_date,
        st.session_state.end_date,
    )
    if _covers:
        st.markdown(_covers)

    fig_weekly, _circled_weeks = _weekly_chart(wp_df, weekly_protocol)

    st.plotly_chart(
        fig_weekly,
        use_container_width=True
    )

    # TD-192: the approved text said that a gap means there were no tests.
    # For the only gap in the data that isn't so: Signal's tests ran, and all
    # of them met OONI's zero-accuracy rules (ADR-0017).
    st.caption(
        "Each point covers seven days, or fewer in the first and last week of "
        "the data (1 June 2023 and 30 June 2025). Weeks are shown whole, so "
        "the first and last can reach beyond the dates you chose. A gap in "
        "the line means that no test was counted. That happens only for "
        "Signal, from November 2023 to January 2024: tests were run, but "
        "OONI's rules for unreliable results set them all aside."
    )

    st.caption(
        f"Of {len(wp_df)} {'week' if len(wp_df) == 1 else 'weeks'} shown for "
        f"{weekly_protocol}, {_circled_weeks} "
        f"{'is' if _circled_weeks == 1 else 'are'} marked with a grey circle: "
        "very few tests that week, or too little history to compare with."
    )

    st.markdown(
        """
**Telegram:** a test is anomalous when Telegram's website failed, or when all connections or all web requests to its servers failed. The website alone was the reason in 2,056 of 2,349 flagged tests; in many of those, some of the servers failed too. OONI also flags tests in which only some servers failed. That adds 419 tests: 2,768 against our 2,349, out of 50,905.

**The blocked rate** divides by every single check, including plain connections (TCP), where blocking can't be recognised. For Telegram those are about 45% of all checks. So a low blocked rate doesn't mean that little failed.

**Psiphon:** a failed start is recorded as failed, not as anomalous, so its anomalous rate is 0. **dnscheck** tests DNS resolvers, not an app. OONI gives no verdict for it, so that figure is CLIO's alone.

**Rule change (16 December 2026, applied to every week):** a connection reset on a plain http:// request now counts as blocked. This raised Telegram's blocked counts across 2023–2025. See Methodology → Corrections and rule changes.
"""
    )

    _csv_df = wp_df.copy()
    _days = [week_days(week) for week in _csv_df["week_start_date"]]
    _csv_df["first_day"] = [first for first, _ in _days]
    _csv_df["last_day"] = [last for _, last in _days]
    _csv_df["week_start_date"] = pd.to_datetime(_csv_df["week_start_date"]).dt.date
    csv_download_button(
        _csv_df[[
            "week_start_date",
            "first_day",
            "last_day",
            "test_name",
            "anomalous_count",
            "anomalous_total_scored",
            "anomalous_rate",
            "blocked_count",
            "blocked_total_observations",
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
        range_text=f"{_first_day:%Y-%m-%d} to {_last_day:%Y-%m-%d}",
    )

st.divider()

attribution_footer(["OONI"], _weekly_snapshot)
