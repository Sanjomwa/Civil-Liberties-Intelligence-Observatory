import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from components.status import render_state_badge, render_confidence_badge
from components.trust import render_trust_strip, attribution_footer
from core.config import COUNTRY
from core.filters import render_sidebar
from core.state import init_state
from core.theme import apply_layout, protocol_color, confidence_color, inject_css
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


init_state()
render_sidebar()


df = get_protocol_regimes(
    st.session_state.start_date,
    st.session_state.end_date,
)

if df.empty:
    st.warning("No protocol regime data available.")
    st.stop()

df = _ensure_protocol_intelligence_columns(df)
latest_date = df["date_key"].max()
latest_all_protocols = df[df["date_key"] == latest_date]


st.title("🔗 Protocol Intelligence")

st.caption(
    f"Regime state, stress and statistical confidence by protocol for OONI "
    f"measurements in {COUNTRY} (data currently covers June 2023 – June "
    f"2025). A protocol-level shift needs two or more networks escalated on "
    f"the same day. When only one network is escalated, the day is shown as "
    f"a single-network anomaly: real at that network, but not evidence of a "
    f"protocol-wide change. Consolidates the former Protocol Regime Monitor "
    f"and Protocol Stress Intelligence Observatory pages (TD-16) — both read "
    f"the same underlying mart; this page removes the duplication rather than "
    f"just relocating it."
)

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

# TD-189: Critical Shifts and Elevated Protocols count protocol-level days
# only (two or more escalated networks); single-network days are counted
# separately.
# TD-189: these KPIs, the stress card and the state badge describe one
# date only, so each label names it.
latest_date_text = pd.Timestamp(latest_date).strftime("%d %b %Y")

k1, k2, k3, k4, k5 = st.columns(5)
k1.metric(
    f"Protocols monitored on {latest_date_text}",
    f"{latest_all_protocols['protocol'].nunique()}",
)
k2.metric(
    f"Elevated protocols on {latest_date_text}",
    f"{(latest_all_protocols['trend_state'] == 'HIGH_PROTOCOL_ANOMALY').sum()}",
)
k3.metric(
    f"Critical shifts on {latest_date_text}",
    f"{(latest_all_protocols['trend_state'] == 'CRITICAL_PROTOCOL_SHIFT').sum()}",
)
k4.metric(
    f"Single-network anomalies on {latest_date_text}",
    f"{(latest_all_protocols['trend_state'] == 'SINGLE_NETWORK_ANOMALY').sum()}",
)
k5.metric(
    f"Mean regime confidence on {latest_date_text}",
    _format_number(latest_all_protocols["regime_confidence"].mean()),
    help=(
        "Average of the 0–1 regime_confidence score across protocols on the "
        "latest date. It reflects effect size and sample quality, not the "
        "confidence badge."
    ),
)

st.divider()

protocol = st.selectbox(
    "Select Protocol",
    sorted(df["protocol"].dropna().unique()),
)

protocol_df = df[df["protocol"] == protocol].sort_values("date_key")
latest_protocol = protocol_df.iloc[-1]
protocol_date_text = pd.Timestamp(latest_protocol["date_key"]).strftime("%d %b %Y")

c1, c2, c3 = st.columns(3)

c1.metric(
    f"Stress on {protocol_date_text}",
    _format_number(latest_protocol["protocol_stress_score"]),
)

with c2:
    render_state_badge(
        f"State on {protocol_date_text}",
        latest_protocol["protocol_state"],
        protocol_color(latest_protocol["protocol_state"]),
    )

with c3:
    render_confidence_badge(
        "Confidence",
        latest_protocol["confidence_level"],
        confidence_color(latest_protocol["confidence_level"]),
    )

st.divider()

tab_regime, tab_reliability = st.tabs([
    "Stress Heatmap & Regime Ranking",
    "Reliability & Per-App Breakdown",
])

with tab_regime:
    st.subheader("Protocol Stress Heatmap")

    st.markdown("""
    This heatmap shows protocol-level measurement anomalies over time across
    every monitored protocol at once. Higher intensity means OONI tests on
    that protocol rose further above their own historical baseline; a fall
    below baseline scores 0. Bright regions indicate elevated statistical anomaly for
    that specific protocol -- this does not measure coordination or
    synchronization across protocols.
    """)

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

    st.markdown(
        f"Detailed regime evolution for **{protocol}**: stress score, anomaly "
        "behavior, and confidence-adjusted reliability."
    )

    if protocol == "tcp":
        # TD-188/189: TCP has no stress score and its anomaly score is 0 by
        # construction, so a line at 0 would read as "no change measured".
        st.caption(
            "No stress or anomaly line for TCP: no blocking state is "
            "measurable at this layer, so stress is not computed and the "
            "anomaly score is 0 by construction."
        )
    else:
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
    apply_layout(fig_conf, f"{protocol} Statistical Confidence")
    fig_conf.update_layout(
        xaxis_title="Date",
        yaxis_title="Confidence",
        yaxis=dict(range=[0, 1]),
        # One state per date, so the traces never share an x value; overlay
        # keeps each bar full width.
        barmode="overlay",
        legend_title_text="State",
    )
    st.plotly_chart(fig_conf, use_container_width=True)

    st.divider()

    st.subheader("Protocol Ranking (latest date in range)")

    st.markdown(
        "Protocols ranked by their latest protocol stress score in the "
        "selected date range — which protocol families' OONI tests rose "
        "furthest above their own baseline. The data ends in June "
        "2025; this is not a current reading."
    )

    ranked = latest_all_protocols.sort_values("protocol_stress_score", ascending=False)
    st.dataframe(
        ranked[[
            "protocol",
            "protocol_state",
            "escalation_level",
            "state_driving_family",
            "escalated_networks",
            "measured_networks",
            "protocol_stress_score",
            "regime_confidence",
            "severe_obs_share",
            "elevated_obs_share",
            "insufficient_obs_share",
            "sample_quality_score",
        ]],
        use_container_width=True,
        hide_index=True,
    )

    st.caption(
        "state_driving_family names which test family (dns = dedicated "
        "dnscheck resolver testing; messaging / circumvention = DNS/TCP/TLS/"
        "HTTP checks embedded in app-specific tests) triggered the protocol "
        "state. Shares are computed within each family's own volume, never "
        "pooled across families (TD-49) — a high-volume quiet family cannot "
        "mask a small loud one. escalated_networks and measured_networks "
        "count networks (ASNs) in the driving family; escalation_level keeps "
        "the severe or elevated level on single-network days. On an "
        "escalated or single-network day, stress and confidence come from "
        "the escalated networks' own evidence."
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

    st.markdown(
        """
        Full-resolution breakdown by individual app (`test_name`) and protocol
        layer, at monthly grain -- the one place in the pipeline where per-app
        attribution (Telegram vs. WhatsApp vs. Signal vs. Psiphon) survives
        without being collapsed into a coarser family label.
        """
    )

    blocking_df = get_protocol_blocking_summary(
        st.session_state.start_date,
        st.session_state.end_date,
    )

    if blocking_df.empty:
        st.warning("No per-app protocol blocking data available.")
    else:
        render_trust_strip(
            snapshot_at=blocking_df["extracted_at"].max(),
            max_date=blocking_df["month_date"].max(),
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
        app_protocol_summary["blocking_signal_rate"] = (
            app_protocol_summary["blocking_signal_count"]
            / app_protocol_summary["total_experiment_results"]
        )

        fig_apps = px.bar(
            app_protocol_summary,
            x="test_name",
            y="blocking_signal_count",
            color="protocol",
            barmode="group",
        )
        apply_layout(fig_apps, "Blocking Signals by App and Protocol Layer")
        st.plotly_chart(fig_apps, use_container_width=True)
        st.info(
            "Counts observations flagged as blocking signals (not just raw "
            "observations) per app and per protocol layer -- DNS, TCP, TLS, "
            "HTTP. These are OONI vantage-point signals: observed as "
            "unreachable from a Kenyan probe, not a confirmed claim about "
            "where in the network path the interference occurs (TD-95)."
        )

        st.dataframe(
            app_protocol_summary[[
                "test_name",
                "protocol",
                "total_experiment_results",
                "blocking_signal_count",
                "dns_blocking_events",
                "tcp_blocking_events",
                "tls_blocking_events",
                "http_blocking_events",
                "blocking_signal_rate",
            ]].sort_values(["test_name", "protocol"]),
            use_container_width=True,
            hide_index=True,
        )

st.divider()

attribution_footer(["OONI"], snapshot_at=latest_all_protocols.iloc[0]["snapshot_at"])
