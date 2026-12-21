import streamlit as st

from core.config import COUNTRY
from core.filters import render_sidebar
from core.state import init_state
from core.theme import inject_css
from services.marts import get_protocol_regimes


def _safe_count(records) -> int:
    try:
        return len(records)
    except TypeError:
        return 0


def _is_empty(records) -> bool:
    if records is None:
        return True
    if hasattr(records, "empty"):
        return bool(records.empty)
    return _safe_count(records) == 0


inject_css()
init_state()
render_sidebar()


st.title("🛰️ CLIO — Civil Liberties Intelligence Observatory")

st.caption(
    f"Historical network-measurement anomalies from OONI. "
    f"{COUNTRY} is the current pilot country."
)

st.info(
    "ACLED-based content was withdrawn in November 2026. CLIO no longer uses ACLED data."
)

st.info(
    "Corrections: CLIO has corrected and retracted findings in public. Most "
    "notably, an earlier claim of '177 same-day DNS interference signals in "
    "Kenya on 25 June 2024' was wrong (the corrected count is 0). Before "
    "citing anything, see Methodology → Corrections and rule changes."
)

st.divider()


# ============================================================
# SYSTEM STATUS
# ============================================================

try:
    protocols = get_protocol_regimes(st.session_state.start_date, st.session_state.end_date)
except Exception:
    protocols = []

if _is_empty(protocols):
    st.warning(
        "Dashboard summary data is currently unavailable. This page remains "
        "available while deployment credentials, BigQuery permissions, or "
        "reporting mart availability are checked."
    )

_protocol_days_help = None
if not _is_empty(protocols) and {"date_key", "protocol"} <= set(protocols.columns):
    _protocol_days_help = (
        "One per date and protocol: "
        f"{protocols['date_key'].nunique()} days × "
        f"{protocols['protocol'].nunique()} protocols in the selected range."
    )

st.metric(
    "Protocol-days covered",
    _safe_count(protocols),
    help=_protocol_days_help,
)

st.divider()


# ============================================================
# WHAT CLIO IS AND ISN'T
# ============================================================

st.subheader("What CLIO is")

st.markdown(
    """
CLIO shows network-measurement results from OONI probes, with
confidence-qualified indicators derived from them, some of them
experimental. The data is historical: OONI measurements run to June 2025.
Kenya is the current pilot country — the methodology is designed to
generalize; so far it has been applied only to Kenya.

Each page names its data sources. Several measures are experimental and
are labelled as such on the page. Where evidence is sparse or a statistical
window is unreliable, the platform says so rather than manufacturing false
precision.
"""
)

st.subheader("What CLIO isn't")

st.markdown(
    """
CLIO is **observational and historical, not operational**. It does not
identify individuals, track users, exploit networks, or provide real-time
operational surveillance. It derives confidence-qualified indicators
from historical data — it is not a live alerting system, and its
outputs are evidence-weighted indicators, not definitive proof of intent or
causality. See the Methodology page's 'Using CLIO findings' section before
citing any finding.
"""
)

st.divider()


# ============================================================
# PAGE GUIDE
# ============================================================

st.subheader("What's on each page")

page_guide = [
    ("📈 Weekly Signal by App",
     "OONI weekly anomalous and blocked rates, per app test (Telegram, WhatsApp, Signal and others)."),
    ("🔗 Protocol Intelligence",
     "Protocol-level (DNS/TCP/TLS/HTTP) regime classification, stress heatmap, and per-app blocking breakdown."),
    ("🧬 Network Measurement Profiles (ASN)",
     "Per-network (ASN) measurement profiles: an experimental blocking-signal rate (blocking signals per 1,000 "
     "observations, compared with the rate for all of Kenya) and evidence "
     "reliability for OONI probes on each network. Not a ranking of operators."),
    ("🧠 Methodology & Statistical Guardrails",
     "How each signal is checked, weighted, and guarded against overstatement before it reaches a score, and what has not been validated."),
]

for label, desc in page_guide:
    st.markdown(f"**{label}** — {desc}")

st.divider()


# ============================================================
# SUGGESTED READING ORDER
# ============================================================

st.subheader("Suggested reading order")

col_a, col_b = st.columns(2)

with col_a:
    st.markdown("**If you're a journalist or NGO / human-rights / legal reader**")
    st.markdown(
        """
        1. 🧠 Methodology & Statistical Guardrails — start with "Using CLIO findings": how to cite and describe a finding, and what it cannot show
        2. 📈 Weekly Signal by App — the per-app series (Telegram, WhatsApp, Signal)
        3. 🔗 Protocol Intelligence — protocol-level context; messaging figures there combine three apps
        """
    )
    st.caption(
        "These are CLIO's two identified primary users — both need to know "
        "what a number was derived from and what it does not show, not just "
        "a raw score."
    )

with col_b:
    st.markdown("**If you're evaluating the methodology itself**")
    st.markdown(
        """
        1. 🧠 Methodology & Statistical Guardrails — start with the guardrails and "Corrections and rule changes"
        2. 🔗 Protocol Intelligence — see the underlying signal quality
        """
    )

st.divider()


# ============================================================
# CAVEATS, UPFRONT
# ============================================================

st.subheader("Before you rely on a finding")

st.warning(
    """
    **Data coverage is bounded.** OONI-driven daily marts are currently
    bounded to June 2023 – June 2025, pending a data-spine widening. This
    is a real, disclosed limitation — see the Methodology page for detail.
    """
)

st.info(
    """
    **CLIO's OONI-derived intelligence layer is non-commercial and
    grant/public-interest-funded** for the foreseeable term, not a product
    for sale — see the project README's "Data Licensing & Attribution"
    section before using any finding commercially.
    """
)
