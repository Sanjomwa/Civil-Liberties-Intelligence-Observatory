from datetime import date

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from components.charts import percent_axis
from components.status import (
    render_confidence_badge,
    render_data_unavailable,
    render_no_data,
    render_state_badge,
)
from components.trust import (
    attribution_footer,
    csv_download_button,
    render_trust_strip,
)
from core.config import COUNTRY
from core.filters import date_box, range_is_valid, render_sidebar
from core.periods import covers_note, month_end
from core.state import init_state
from core.theme import apply_layout, protocol_color, confidence_color, inject_css
from services.bq import DataUnavailable
from services.marts import get_protocol_regimes, get_protocol_blocking_summary


inject_css()


def _ensure_protocol_intelligence_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Make the page resilient to mart versions with partial protocol fields."""

    normalized = df.copy()

    if "protocol_stress_score" not in normalized.columns:
        if "anomaly_score" in normalized.columns:
            normalized["protocol_stress_score"] = normalized["anomaly_score"]
        else:
            normalized["protocol_stress_score"] = pd.NA

    defaults = {
        "protocol_state": "UNKNOWN",
        "escalation_level": None,
        "escalated_networks": pd.NA,
        "measured_networks": pd.NA,
        "confidence_level": "UNKNOWN",
        "regime_confidence": pd.NA,
        "severe_obs_share": 0.0,
        "elevated_obs_share": 0.0,
        "insufficient_obs_share": 0.0,
        "observation_volume": pd.NA,
    }

    for column, default in defaults.items():
        if column not in normalized.columns:
            normalized[column] = default

    for column in [
        "protocol_stress_score",
        "regime_confidence",
        "severe_obs_share",
        "elevated_obs_share",
        "insufficient_obs_share",
        "observation_volume",
    ]:
        normalized[column] = pd.to_numeric(normalized[column], errors="coerce")

    return normalized


def _format_number(value, fallback: str = "N/A") -> str:
    if pd.isna(value):
        return fallback
    return f"{float(value):.2f}"


ESCALATED_PROTOCOL_STATES = ("SEVERE_ELEVATION", "ELEVATED")

STRESS_SCALE_NOTE = (
    "Stress is a 0–100 index of how far a protocol rose above its own "
    "baseline, not a percentage or a severity scale. A first rise from a "
    "flat history scores a fixed 100 and an isolated signal a fixed 40."
)

DAY_VIEW_LIMITS = (
    "**Read this before you quote a day.** The result covers blocking signals "
    "only, compared with the same networks' 30 days before. Two things can "
    "hide a real problem. Timeouts aren't blocking signals, however many "
    "there are. And an event that lasts for days raises its own comparison "
    "level, so later days can read as normal. On 22 November 2024, HTTP reads "
    "NORMAL_RANGE while 487 of 845 Telegram web requests failed. The "
    "confidence badge is about the amount of data. It doesn't say how sure we "
    "are that nothing was blocked. Check the app's own chart on Weekly Signal "
    "by App."
)


def _peak_stress(frame: pd.DataFrame):
    """(value, date, protocol, state) of the highest non-NULL stress in frame.

    Ties go to the earliest date, then the protocol name in alphabetical
    order. Returns (None, None, None, None) when every stress is NULL.
    """
    scored = frame[frame["protocol_stress_score"].notna()]
    if scored.empty:
        return None, None, None, None
    top = scored[scored["protocol_stress_score"] == scored["protocol_stress_score"].max()]
    row = top.sort_values(["date_key", "protocol"]).iloc[0]
    return (
        float(row["protocol_stress_score"]),
        pd.Timestamp(row["date_key"]).date(),
        row["protocol"],
        row["protocol_state"],
    )


def _peak_note(frame: pd.DataFrame):
    """What to say below a peak, or None when no day has a score."""
    value, day, name, state = _peak_stress(frame)
    if value is None:
        return None
    if value == 0:
        return "No rise above the usual level in this range."
    days = int((frame["protocol_stress_score"] == value).sum())
    if days > 1:
        return (
            f"Peak stress {value:.2f}, reached on {days} protocol-days. The "
            f"first: {name} on {day:%d %b %Y}."
        )
    return f"Peak stress: {name} on {day:%d %b %Y} ({state})."


def _range_text(frame: pd.DataFrame) -> str:
    first = pd.Timestamp(frame["date_key"].min())
    last = pd.Timestamp(frame["date_key"].max())
    return f"{first:%d %b %Y} – {last:%d %b %Y}"


def _protocol_ranking(frame: pd.DataFrame) -> pd.DataFrame:
    """One row per protocol over the range, most escalated days first."""
    rows = []
    for name, part in frame.groupby("protocol"):
        _value, peak_date, _p, _s = _peak_stress(part)
        peak = part["protocol_stress_score"].max()
        if peak == 0:
            # Nothing rose, so no day is the day of the peak.
            peak_date = None
        shift = int(part["protocol_state"].isin(ESCALATED_PROTOCOL_STATES).sum())
        single = int((part["protocol_state"] == "SINGLE_NETWORK_ANOMALY").sum())
        rows.append({
            "protocol": name,
            "protocol_level_shift_days": shift,
            "single_network_days": single,
            "escalated_days": shift + single,
            "peak_stress": None if pd.isna(peak) else float(peak),
            "peak_stress_date": peak_date,
            "days_in_range": int(part["date_key"].nunique()),
        })
    ranking = pd.DataFrame(rows)
    ranking["_null_last"] = ranking["peak_stress"].isna()
    ranking = ranking.sort_values(
        ["escalated_days", "_null_last", "peak_stress", "protocol"],
        ascending=[False, True, False, True],
    )
    return ranking.drop(columns="_null_last").reset_index(drop=True)


init_state()
render_sidebar()


# The title comes before the query, so that a page without data has a name.
st.title("🔗 Protocol Intelligence")

st.markdown(
    f"How OONI's tests in {COUNTRY} behaved at each layer of a connection "
    "(DNS, TCP, TLS, HTTP), from June 2023 to June 2025. On a **shift day**, "
    "two or more networks rose above their usual level. On a **single-network "
    "day**, only one did: the signals were recorded there, but they say "
    "nothing about the rest of the country. The states, the stress score and "
    "their limits are experimental and haven't been validated."
)

if not range_is_valid():
    st.stop()

try:
    df = get_protocol_regimes(
        st.session_state.start_date,
        st.session_state.end_date,
    )
except DataUnavailable:
    render_data_unavailable()
    st.stop()

if df.empty:
    render_no_data()
    st.stop()

df = _ensure_protocol_intelligence_columns(df)
latest_date = df["date_key"].max()
latest_all_protocols = df[df["date_key"] == latest_date]


def _version_or_none(value):
    # feature_version and intelligence_version are nullable in the mart
    # contract; the trust strip prints "—" for None, but pd.NA would raise
    # in its `or` test and NaN would print "nan".
    return None if pd.isna(value) else value


render_trust_strip(
    reporting_version=latest_all_protocols.iloc[0]["reporting_version"],
    feature_version=_version_or_none(latest_all_protocols.iloc[0]["feature_version"]),
    intelligence_version=_version_or_none(
        latest_all_protocols.iloc[0]["intelligence_version"]
    ),
    snapshot_at=latest_all_protocols.iloc[0]["snapshot_at"],
    max_date=latest_date,
)

st.divider()

# Range summary: the KPIs count protocol-days over the selected range.
st.caption(
    f"Selected range: {_range_text(df)} ({df['date_key'].nunique()} days with "
    f"data). Counts are protocol-days: one per date and protocol."
)

_shift_rows = df[df["protocol_state"].isin(ESCALATED_PROTOCOL_STATES)]
_single_rows = df[df["protocol_state"] == "SINGLE_NETWORK_ANOMALY"]

# 2 × 2 so labels do not truncate (as TD-167)
k1, k2 = st.columns(2)
k1.metric("Shift days (one per date and protocol)", f"{len(_shift_rows)}")
k2.metric(
    "Single-network days (one per date and protocol)", f"{len(_single_rows)}"
)
st.caption(
    f"They fall on {_shift_rows['date_key'].nunique()} and "
    f"{_single_rows['date_key'].nunique()} different dates."
)
k3, k4 = st.columns(2)
k3.metric("Protocols monitored in range", f"{df['protocol'].nunique()}")
k4.metric("Peak stress in range", _format_number(_peak_stress(df)[0]))
_range_peak_note = _peak_note(df)
if _range_peak_note:
    k4.caption(_range_peak_note)
st.caption(STRESS_SCALE_NOTE)

_SNAPSHOT_AT = latest_all_protocols.iloc[0]["snapshot_at"]
_RANGE_TEXT = _range_text(df)

with st.expander(
    "Which days? Protocol-level shift days and single-network anomaly days in range"
):
    _escalated_days = df[
        df["protocol_state"].isin(
            (*ESCALATED_PROTOCOL_STATES, "SINGLE_NETWORK_ANOMALY")
        )
    ][[
        "date_key",
        "protocol",
        "protocol_state",
        "escalation_level",
        "escalated_networks",
        "measured_networks",
        "protocol_stress_score",
        "confidence_level",
    ]].sort_values(["date_key", "protocol"])
    # Display copy only: dates without a time part (df itself is unchanged).
    _escalated_days["date_key"] = pd.to_datetime(
        _escalated_days["date_key"]
    ).dt.date
    st.dataframe(_escalated_days, hide_index=True, use_container_width=True)
    csv_download_button(
        _escalated_days,
        title="CLIO protocol-level shift days and single-network anomaly days",
        slug="shift_days",
        key="csv_which_days",
        snapshot_at=_SNAPSHOT_AT,
        range_text=_RANGE_TEXT,
    )

st.divider()

protocol = st.selectbox(
    "Select Protocol",
    sorted(df["protocol"].dropna().unique()),
)

protocol_df = df[df["protocol"] == protocol].sort_values("date_key")

st.markdown("**Selected range**")

p_value, p_date, _p_protocol, p_state = _peak_stress(protocol_df)
_protocol_peak_note = _peak_note(protocol_df)
r1, r2 = st.columns(2)
r1.metric("Peak stress in range", _format_number(p_value))
if _protocol_peak_note:
    r1.caption(_protocol_peak_note)
r2.metric(
    "Peak stress date (the first, if several)",
    f"{p_date:%d %b %Y}" if p_value else "—",
)
if p_value:
    r2.caption(f"State that day: {p_state}")

state_counts_range = protocol_df["protocol_state"].value_counts()
# 2 × 2 so labels do not truncate (as TD-167)
_range_row1 = st.columns(2)
_range_row2 = st.columns(2)
r3, r4 = _range_row1
r5, r6 = _range_row2
r3.metric(
    "Protocol-level shift days",
    f"{int(protocol_df['protocol_state'].isin(ESCALATED_PROTOCOL_STATES).sum())}",
)
r4.metric(
    "Single-network anomaly days",
    f"{int(state_counts_range.get('SINGLE_NETWORK_ANOMALY', 0))}",
)
r5.metric("Normal days", f"{int(state_counts_range.get('NORMAL_RANGE', 0))}")
r6.metric(
    "Insufficient-data days",
    f"{int(state_counts_range.get('INSUFFICIENT_DATA', 0))}",
)
_listed_states = {
    *ESCALATED_PROTOCOL_STATES,
    "SINGLE_NETWORK_ANOMALY",
    "NORMAL_RANGE",
    "INSUFFICIENT_DATA",
}
_other_states = [
    f"{state} {int(count)}"
    for state, count in state_counts_range.items()
    if state not in _listed_states
]
if _other_states:
    st.caption(f"Other states in range: {', '.join(sorted(_other_states))}.")
st.caption(STRESS_SCALE_NOTE)

st.markdown("**Day view**")

_dates = pd.to_datetime(df["date_key"]).dt.date
first_day = _dates.min()
last_day = _dates.max()
_chosen = st.session_state.get("inspect_day")
if not isinstance(_chosen, date) or not (first_day <= _chosen <= last_day):
    st.session_state["inspect_day"] = last_day
date_box(
    "Day to inspect", "inspect_day", min_value=first_day, max_value=last_day
)
inspect_day = st.session_state["inspect_day"]
day_text = f"{inspect_day:%d %b %Y}"

day_df = df[_dates == inspect_day]
day_match = day_df[day_df["protocol"] == protocol]

if day_match.empty:
    st.info(f"No data for {protocol} on {day_text}.")
else:
    day_row = day_match.iloc[0]
    # TD-192: the result and its limits side by side, so that one is not
    # read, or captured, without the other.
    day_result, day_limits = st.columns([2, 3])
    with day_result:
        st.metric(
            f"Stress on {day_text}",
            _format_number(day_row["protocol_stress_score"]),
        )
        render_state_badge(
            f"State on {day_text}",
            day_row["protocol_state"],
            protocol_color(day_row["protocol_state"]),
        )
        render_confidence_badge(
            f"Confidence on {day_text}",
            day_row["confidence_level"],
            confidence_color(day_row["confidence_level"]),
        )
    day_limits.warning(DAY_VIEW_LIMITS)

st.caption(f"All protocols on {day_text}")
_day_table = day_df[[
    "protocol",
    "protocol_state",
    "escalation_level",
    "escalated_networks",
    "measured_networks",
    "protocol_stress_score",
    "confidence_level",
    "state_driving_family",
]].sort_values("protocol")
st.dataframe(
    _day_table,
    hide_index=True,
    use_container_width=True,
)
csv_download_button(
    _day_table,
    title=f"CLIO protocol states on {day_text}",
    slug=f"day_view_{inspect_day:%Y%m%d}",
    key="csv_day_view",
    snapshot_at=_SNAPSHOT_AT,
    range_text=day_text,
)
st.caption(
    "state_driving_family is the test family whose evidence set the day's "
    "state (dns = dedicated dnscheck resolver testing; messaging / "
    "circumvention = DNS, TCP, TLS and HTTP checks inside app tests). "
    "escalated_networks and measured_networks count networks (ASNs) in that "
    "family on that day; escalation_level keeps the severe or elevated level "
    "on single-network days. Shares are computed within each family's own "
    "volume, never pooled across families."
)
st.caption(
    "Messaging combines Telegram, WhatsApp and Signal, so trouble with one app "
    "can disappear among the others. How much depends on the layer: Telegram "
    "makes up about 3% of the messaging checks at DNS, 19% at TLS and 73% at "
    "HTTP."
)

st.divider()

tab_regime, tab_reliability = st.tabs([
    "Stress Heatmap & Regime Ranking",
    "Reliability & Per-App Breakdown",
])

with tab_regime:
    st.subheader("Protocol Stress Heatmap")

    st.markdown(
        "Each row is a protocol, each column a day. Brighter means that "
        "blocking signals rose further above that protocol's usual level. A "
        "fall scores 0. TCP isn't shown, because blocking can't be recognised "
        "there. An empty day had too little data. The map doesn't show whether "
        "protocols moved together."
    )

    heat = df.pivot_table(
        index="protocol",
        columns="date_key",
        values="protocol_stress_score",
    )

    fig_heat = go.Figure(
        data=go.Heatmap(z=heat.values, x=heat.columns, y=heat.index)
    )
    apply_layout(fig_heat, "Protocol Stress Over Time")
    fig_heat.update_layout(height=500, xaxis_title="Date", yaxis_title="Protocol")
    st.plotly_chart(fig_heat, use_container_width=True)

    st.divider()

    st.subheader(f"{protocol} Regime Evolution")

    if protocol == "tcp":
        # TD-188/189: TCP has no stress score and its anomaly score is 0 by
        # construction, so a line at 0 would read as "no change measured".
        st.caption(
            "No stress or anomaly line for TCP: no blocking state is "
            "measurable at this layer, so stress is not computed and the "
            "anomaly score is 0 by construction."
        )
    else:
        st.markdown(
            f"Daily stress and anomaly scores for **{protocol}**, then the "
            "evidence score."
        )
        # TD-189: stress is 0–100; the anomaly score is an unbounded |z|, so
        # each gets its own y-axis.
        fig_detail = go.Figure()
        fig_detail.add_trace(go.Scatter(
            x=protocol_df["date_key"],
            y=protocol_df["protocol_stress_score"],
            name="Stress score (0–100, left)",
            line=dict(color="#E8593C", width=3),
        ))
        if "anomaly_score" in protocol_df.columns:
            fig_detail.add_trace(go.Scatter(
                x=protocol_df["date_key"],
                y=protocol_df["anomaly_score"],
                name="Anomaly score (|z|, right)",
                line=dict(color="#2EC4B6", dash="dash"),
                yaxis="y2",
            ))
        apply_layout(fig_detail, f"{protocol} Stress & Anomaly")
        fig_detail.update_layout(
            xaxis_title="Date",
            yaxis=dict(title="Stress score", range=[0, 100]),
            yaxis2=dict(
                title="Anomaly score (|z|)",
                overlaying="y",
                side="right",
                showgrid=False,
            ),
        )
        st.plotly_chart(fig_detail, use_container_width=True)

    # TD-189: one trace per state present, so the colours have a key.
    fig_conf = go.Figure()
    for state in protocol_df["protocol_state"].dropna().unique():
        state_df = protocol_df[protocol_df["protocol_state"] == state]
        fig_conf.add_trace(go.Bar(
            x=state_df["date_key"],
            y=state_df["regime_confidence"],
            marker_color=protocol_color(state),
            name=state,
            showlegend=True,
        ))
    apply_layout(fig_conf, f"{protocol}: evidence score (not the confidence badge)")
    fig_conf.update_layout(
        xaxis_title="Date",
        yaxis_title="Evidence score",
        yaxis=dict(range=[0, 1]),
        # One state per date, so the traces never share an x value; overlay
        # keeps each bar full width.
        barmode="overlay",
        legend_title_text="State",
    )
    st.plotly_chart(fig_conf, use_container_width=True)
    st.caption(
        "This score mixes the size of a change with the amount of data, so it "
        "is low on quiet days even when the badge says HIGH. Cite the badge."
    )

    st.divider()

    st.subheader("Protocol Ranking (selected range)")

    st.markdown(
        "Protocols ranked by how many days in the selected range they were "
        "escalated (protocol-level shift days plus single-network anomaly "
        "days), then by peak stress. The data ends in June 2025; this is "
        "not a current reading."
    )

    _ranking = _protocol_ranking(df)
    st.dataframe(
        _ranking,
        use_container_width=True,
        hide_index=True,
    )
    csv_download_button(
        _ranking,
        title="CLIO protocol ranking (selected range)",
        slug="protocol_ranking",
        key="csv_protocol_ranking",
        snapshot_at=_SNAPSHOT_AT,
        range_text=_RANGE_TEXT,
    )

    st.caption(
        "protocol_level_shift_days count days when two or more networks "
        "were escalated on the protocol; single_network_days count days "
        "when exactly one was. peak_stress is the highest daily stress in "
        "the range (0–100, rises above baseline only) and peak_stress_date the "
        "first day it was reached. days_in_range is the "
        "number of dates with data for the protocol."
    )

    _protocol_volume_stats = df.groupby("protocol").agg(
        max_stress=("protocol_stress_score", "max"),
    )
    # TD-188: TCP's stress score is NULL (no blocking state measurable), so
    # it is kept out of the quiet-protocol caption and gets its own.
    _quiet_protocols = [
        p for p in _protocol_volume_stats.index[
            _protocol_volume_stats["max_stress"].fillna(0) <= 0.01
        ].tolist()
        if p != "tcp"
    ]

    if "tcp" in _protocol_volume_stats.index:
        st.caption(
            "TCP is shown as 'no blocking state measurable'. In this data a "
            "TCP-level block can only appear as a timeout, and a timeout is "
            "recorded as a connection failure, not as a blocking signal, so "
            "this layer cannot register interference. It is not evidence "
            "that TCP was unaffected."
        )

    # TD-189 (P1C-020): state only what is computed for the selected range.
    for _quiet in _quiet_protocols:
        _q = df[df["protocol"] == _quiet]
        _states = _q["protocol_state"].value_counts()
        _normal = int(_states.get("NORMAL_RANGE", 0))
        _insufficient = int(_states.get("INSUFFICIENT_DATA", 0))
        _other = len(_q) - _normal - _insufficient
        st.caption(
            f"**{_quiet.upper()} in this range:** maximum stress "
            f"{_format_number(_protocol_volume_stats.loc[_quiet, 'max_stress'])} "
            f"over {_q['date_key'].nunique()} days; NORMAL_RANGE on {_normal} "
            f"days, INSUFFICIENT_DATA on {_insufficient}, other states on "
            f"{_other}. A stress of 0 means no rise above baseline was "
            f"measured at this layer; it does not rule out blocking that this "
            f"layer's tests are not suited to detect."
        )

with tab_reliability:
    st.subheader("Observed State Distribution")

    state_counts = protocol_df["protocol_state"].value_counts().reset_index()
    state_counts.columns = ["protocol_state", "count"]

    fig_states = px.bar(
        state_counts, x="protocol_state", y="count", color="protocol_state",
        # TD-192: the same colours as the badges.
        color_discrete_map={
            state: protocol_color(state)
            for state in state_counts["protocol_state"]
        },
    )
    apply_layout(fig_states, f"{protocol} Observed State Distribution")
    st.plotly_chart(fig_states, use_container_width=True)
    st.info(f"Shows how often {protocol} entered each statistical regime.")

    st.divider()

    st.subheader("Shares behind the protocol state")

    # TD-189 (P1C-020): the three shares come from different families (MAX,
    # MAX, MIN), so they are separate lines, not a stack.
    fig_reliability = go.Figure()
    for column in ["severe_obs_share", "elevated_obs_share", "insufficient_obs_share"]:
        fig_reliability.add_trace(go.Scatter(
            x=protocol_df["date_key"],
            y=protocol_df[column],
            mode="lines",
            name=column,
        ))
    apply_layout(fig_reliability, f"{protocol}: shares behind the protocol state")
    fig_reliability.update_layout(xaxis_title="Date", yaxis_title="Share of observations")
    st.plotly_chart(fig_reliability, use_container_width=True)
    st.caption(
        "Severe and elevated shares are the highest share in any one test "
        "family; the insufficient share is the lowest, so it is high only "
        "when every family's evidence is sparse."
    )

    st.divider()

    st.subheader("Per-App, Per-Protocol-Layer Blocking Breakdown")

    st.markdown("Blocking signals by app and layer, counted by whole calendar month.")

    _per_app_snapshot = None
    try:
        blocking_df = get_protocol_blocking_summary(
            st.session_state.start_date,
            st.session_state.end_date,
        )
    except DataUnavailable:
        render_data_unavailable()
        blocking_df = None

    if blocking_df is not None and blocking_df.empty:
        render_no_data()
    elif blocking_df is not None:
        _per_app_snapshot = blocking_df["extracted_at"].max()
        _panel_first = pd.Timestamp(blocking_df["month_date"].min()).date()
        _panel_last = month_end(blocking_df["month_date"].max())
        _covers = covers_note(
            "This panel",
            _panel_first,
            _panel_last,
            st.session_state.start_date,
            st.session_state.end_date,
        )
        if _covers:
            st.warning(f"{_covers} Its table is kept by month.")
        render_trust_strip(
            snapshot_at=_per_app_snapshot,
            max_date=_panel_last,
        )
        st.caption(
            "This chart reads a pipeline fact table "
            "(marts.fact_protocol_blocking_summary), which has no version "
            "labels; Snapshot is its extract time."
        )

        app_protocol_summary = blocking_df.groupby(
            ["test_name", "protocol"], as_index=False
        ).agg(
            total_experiment_results=("total_experiment_results", "sum"),
            blocking_signal_count=("blocking_signal_count", "sum"),
            dns_blocking_events=("dns_blocking_events", "sum"),
            tcp_blocking_events=("tcp_blocking_events", "sum"),
            tls_blocking_events=("tls_blocking_events", "sum"),
            http_blocking_events=("http_blocking_events", "sum"),
        )
        # Summed numerator over summed denominator, never an average of the
        # monthly rates. A zero denominator gives NA, not infinity.
        app_protocol_summary["blocking_signal_rate"] = (
            app_protocol_summary["blocking_signal_count"]
            / app_protocol_summary["total_experiment_results"].where(
                app_protocol_summary["total_experiment_results"] > 0
            )
        )

        per_app_measure = st.radio(
            "Show",
            ["Blocking signals (count)", "Blocking-signal rate"],
            horizontal=True,
            key="per_app_measure",
        )

        if per_app_measure == "Blocking-signal rate":
            fig_apps = px.bar(
                app_protocol_summary,
                x="test_name",
                y="blocking_signal_rate",
                color="protocol",
                barmode="group",
            )
            fig_apps.update_yaxes(
                title_text="Share of single checks flagged",
                **percent_axis(),
            )
        else:
            fig_apps = px.bar(
                app_protocol_summary,
                x="test_name",
                y="blocking_signal_count",
                color="protocol",
                barmode="group",
            )
        apply_layout(fig_apps, "Blocking Signals by App and Protocol Layer")
        st.plotly_chart(fig_apps, use_container_width=True)
        # The approved text describes the count view; in the rate view a bar
        # is a share, and more tests don't make it taller.
        if per_app_measure == "Blocking-signal rate":
            st.info(
                "A bar shows the share of single checks flagged as blocking "
                "signals, not of tests. They show what a probe in Kenya saw, "
                "not where the interference happened or who caused it. A rate "
                "from few checks can jump. The table gives the number of "
                "checks."
            )
        else:
            st.info(
                "A bar counts single checks flagged as blocking signals, not "
                "tests. They show what a probe in Kenya saw, not where the "
                "interference happened or who caused it. A taller bar can "
                "simply mean more tests, and a rate from few checks can jump. "
                "The table gives the number of checks."
            )

        _per_app_table = app_protocol_summary[[
            "test_name",
            "protocol",
            "total_experiment_results",
            "blocking_signal_count",
            "dns_blocking_events",
            "tcp_blocking_events",
            "tls_blocking_events",
            "http_blocking_events",
            "blocking_signal_rate",
        ]].sort_values(["test_name", "protocol"])
        st.dataframe(
            _per_app_table,
            use_container_width=True,
            hide_index=True,
        )
        csv_download_button(
            _per_app_table,
            title="CLIO per-app, per-protocol-layer blocking breakdown",
            slug="per_app_breakdown",
            key="csv_per_app",
            snapshot_at=_per_app_snapshot,
            range_text=f"{_panel_first:%d %b %Y} – {_panel_last:%d %b %Y}",
        )

st.divider()

attribution_footer(["OONI"], _SNAPSHOT_AT, _per_app_snapshot)
