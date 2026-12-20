import streamlit as st
import pandas as pd

from core.config import COUNTRY
from core.state import init_state
from core.filters import render_sidebar
from core.theme import inject_css
from components.trust import attribution_footer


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
# HEADER
# ============================================================

st.title("🧠 Methodology & Statistical Guardrails")

st.caption(f"""
Formal statistical controls, anomaly logic, confidence weighting,
and inference protections used across this dashboard's {COUNTRY} pilot.

This page explains **how each signal is checked and weighted before it
reaches a score, and what has not been validated.**
""")

st.divider()


# ============================================================
# SYSTEM OVERVIEW
# ============================================================

st.subheader("System Architecture")

st.markdown("""
The observability stack is composed of four analytical layers:

**1. Raw Measurement Ingestion**

- OONI network measurements
- protocol observations
- platform accessibility signals

**2. Feature Engineering**

Transforms raw measurements into:

- anomaly scores
- rolling baselines
- confidence-weighted anomaly indicators
- protocol reliability metrics

**3. Intelligence Inference**

Applies:

- regime classification
- protocol relationship modeling
- lag dependency inference
- confidence scoring

**4. Reporting Layer**

Produces historical dashboard views of:

- protocol-level measurement anomalies
- per-network (ASN) blocking-signal rates (experimental)
""")

st.divider()


# ============================================================
# ROLLING BASELINE MODEL
# ============================================================

st.subheader("Rolling Baseline Windows")

st.markdown("""
Each protocol is evaluated against its own rolling 30-day trailing average
of `signal_rate` (`baseline_signal_rate_30d`, computed in
`features/protocol_daily_signals.sql`) -- a plain unweighted mean. There is
no decay or weighting term applied to older vs. more recent days anywhere in
this calculation.

This avoids static threshold bias. The trailing mean is compared against a
floor-protected spread, so on a series that is normally zero even one
blocked observation can produce a large z-score. To stop isolated
observations from reading as elevated, one network's day (a single ASN)
needs at least 3 blocking-signal observations before it can be labelled
ELEVATED or SEVERE; a network's day with a large z-score and fewer is
labelled ISOLATED_SIGNAL. The count is per network, not pooled across
networks. The first
day a normally flat series rises is labelled ONSET_FROM_FLAT_BASELINE
(medium confidence) rather than discarded. TCP is labelled 'no blocking
state measurable'. For app tests, HTTP and DNS timeouts are not counted as
unknown evidence when judging confidence, because during an app block they
are the block itself.

Nationally, a protocol-level shift needs two or more networks escalated on the same day in the same test family. The stress score measures rises only: a fall below baseline scores 0. A first rise from a flat history scores a fixed 100 and an isolated signal a fixed 40, because their z-scores are scaled by the floor and are not comparable.

For app tests, Telegram, WhatsApp and Signal are combined into one messaging series per protocol and network. A block on one app is therefore diluted by the other apps' measurements at that layer, strongly where the app is a small share: Telegram is about 3% of messaging DNS observations and about 19% of TLS. The weekly series on the National Stress Observatory and the app-block detector are computed per app and are not diluted this way.

On the Network Measurement Profiles page, each network's figure is its blocking-signal rate: blocking signals per 1,000 observations from probes on that network, excluding TCP, pooled across protocols and test families. Bands compare it with the same rate for all of Kenya: High at 5 times or more, Elevated at 2 to 5 times, Moderate at 1 to 2 times, Low below that. A network with fewer than 30 observed days or 1,000 observations is labelled Insufficient evidence. The bands were fixed before the rates were computed. They describe measurements, not what any network operator did.
""")

st.divider()


# ============================================================
# CONFIDENCE WEIGHTING
# ============================================================

st.subheader("Confidence Weighting Logic")

st.markdown("""
Confidence weighting is not a fixed three-tier lookup table. The weight
actually applied in correlation scoring is continuous, computed per
protocol-day in `intelligence/protocol_relationships.sql`:

`final_confidence_score = LEAST(1.0, 0.60 x sample_quality_score + 0.40 x
strongest_relationship_confidence_score)`

The displayed `rolling_pressure_corr` (retired, ADR-0016; no longer used
for findings) is this value multiplied through the
full chain: the raw rolling `CORR()` between protocol anomaly and national
pressure, x `sample_quality_score`, x `final_confidence_score` -- or, on the
protocol-days where no `protocol_relationships` row exists to join at all
(not merely a low relationship-confidence score, which the formula above
already handles via `COALESCE(..., 0.0)`), a fixed 0.25 fallback in place of
`final_confidence_score` (`protocol_repression_correlation_mart.sql`). This
chain is why the displayed correlation sits well below the raw statistical
correlation -- see "Correlation Strength: Historical Track Record" below.

Low-confidence observations are mathematically suppressed before correlation
scoring by the same multiplication -- this keeps sparse evidence from
producing spuriously strong correlations.
""")

st.divider()


# ============================================================
# VARIANCE GUARDRAILS
# ============================================================

st.subheader("Variance Protection Rules")

rules = pd.DataFrame({
    "Guardrail": [
        "Minimum rolling observations",
        "Zero variance rejection",
        "Sparse baseline rejection",
        "Low sample suppression",
        "Minimum blocking-signal observations for ELEVATED / SEVERE"
    ],
    "Threshold": [
        "18+ observations",
        "stddev > 0",
        "7+ baseline days (min_baseline_days_30d, protocol_daily_signals.sql)",
        "5+ measurements/day (min_measurements_per_day, protocol_daily_signals.sql)",
        "3+ blocking-signal observations on one network's day (min_blocking_signals_for_elevation, protocol_signal_regimes.sql); fewer gives ISOLATED_SIGNAL"
    ]
})

st.dataframe(
    rules,
    use_container_width=True,
    hide_index=True
)

st.markdown("""
Correlation is only computed when statistical validity exists.

Otherwise the system explicitly labels windows as:

- INSUFFICIENT_HISTORY
- ZERO_VARIANCE_WINDOW
- INSUFFICIENT_DATA
""")

st.divider()


# ============================================================
# REGIME CLASSIFICATION
# ============================================================

st.subheader("Protocol Regime Classification")

regimes = pd.DataFrame({
    "Regime": [
        "NORMAL_RANGE",
        "ELEVATED",
        "SEVERE_ELEVATION",
        "SINGLE_NETWORK_ANOMALY",
        "INSUFFICIENT_DATA",
        "BELOW_BASELINE",
        "ONSET_FROM_FLAT_BASELINE",
        "ISOLATED_SIGNAL",
        "NO_BLOCKING_STATE_MEASURABLE"
    ],
    "Meaning": [
        "Anomaly rate within its normal range",
        "Anomaly rate moderately above baseline",
        "Anomaly rate strongly above baseline",
        "Exactly one network escalated on the day; not evidence of a protocol-wide change",
        "Evidence too sparse",
        "Anomaly rate below baseline",
        "First day a normally flat series rises, with 3+ blocking-signal observations (medium confidence)",
        "Large z-score resting on fewer than 3 blocking-signal observations (low confidence)",
        "TCP: a block can only appear as a timeout, recorded as a connection failure, so this layer cannot register interference"
    ]
})

st.dataframe(
    regimes,
    use_container_width=True,
    hide_index=True
)

st.divider()


# ============================================================
# ALIGNMENT STATES
# ============================================================

st.subheader("Correlation Alignment States")

st.caption("Retired pending removal (ADR-0016): alignment states are partly derived from the retired rolling correlation and are no longer used for findings.")

alignment = pd.DataFrame({
    "State": [
        "SYNCHRONIZED_ESCALATION",
        "PROTOCOL_DIVERGENCE",
        "PRESSURE_ONLY",
        "INVERSE_MOVEMENT",
        "NO_CLEAR_ALIGNMENT"
    ],
    "Interpretation": [
        "Protocol and national pressure rise together",
        "Protocol anomaly without national escalation",
        "Pressure rise without protocol anomaly",
        "Protocol moves opposite pressure",
        "No statistically meaningful relation"
    ]
})

st.dataframe(
    alignment,
    use_container_width=True,
    hide_index=True
)

st.divider()


# ============================================================
# LIMITATIONS
# ============================================================

st.subheader("Known Analytical Constraints")

st.warning("""
This framework measures **observable statistical behavior**.

It does **not** prove legal intent or operator attribution.

Interpretation should always be paired with:

- legal context
- public incident chronology
- independent technical verification
""")

st.divider()


# ============================================================
# DATA SOURCES & KNOWN LIMITATIONS
# ============================================================

st.subheader("Data Sources & Known Limitations")

st.dataframe(
    pd.DataFrame({
        "Source": [
            "OONI",
            "ACLED",
            "Google Transparency Report",
            "Lumen Database"
        ],
        "Status": [
            "Real",
            "Withdrawn (Nov 2026)",
            "Internal context (reuse terms undetermined; not presented as a public source)",
            "Synthetic (fabricated)"
        ],
    }),
    use_container_width=True,
    hide_index=True
)

st.warning("""
**Lumen Database data is currently entirely synthetic, and has been
formally benched from this pipeline's scoring (ADR-0004).** It is
generated for development (`scripts/lumen_parquet.py`, a fixed random
seed), not sourced from a real Lumen export.

`legal_pressure_score` was dropped from `composite_pressure_score` on
2026-07-05. The composite was built mainly from ACLED conflict data,
which was withdrawn in November 2026; no live page shows it, and it is
no longer used for findings. `legal_pressure_score` and
`legal_pressure_is_synthetic` remain in the underlying tables, kept for
a future real Lumen-equivalent, but affect no figure on any page.

A real, per-row `is_synthetic` flag is still carried from the staging
layer through every downstream table. Lumen will be reconsidered for
inclusion once a real Lumen export replaces the fabricated dataset.
""")

st.warning("""
**DNS canary misclassification, found and fixed 2026-08-01 (TD-68).**
This project's most-repeated flagship finding -- "177 same-day,
high-confidence DNS-layer interference signals inside Kenya on
June 25, 2024, concentrated on Signal's DNS resolution" -- was
retracted after a live cross-check against OONI's own public API.

The bogon classifier matched any DNS answer shaped like a
private/reserved IP, with no exclusion for `uptime.signal.org`,
Signal's own intentional client-side canary hostname, which is
designed to always resolve to `127.0.0.1` as a benign health check.
OONI's own Signal-test author confirmed independently: "the DNS
results with IP 127.0.0.1 are to be considered normal."

**Fixed and verified against live data:** the June 25, 2024 same-day
count is now correctly 0. The regex-bogon signal traces 100% to
`uptime.signal.org` across the full 761-day ingestion history
(49,883 rows), and the retraction holds across the entire Finance
Bill 2024 window, not just June 25.
""")

st.warning("""
**TLS handshake-success misclassification, found and fixed 2026-08-01
(TD-72).** `handshake_success` was structurally `NULL` for 100% of
the 422,487 rows in the TLS observation table, across every app
tested (Signal, WhatsApp, Telegram, Psiphon) -- a copy-paste of a
JSONPath from an unrelated data shape. As a result, 386,617 of those
422,487 rows (91.5%), every genuinely successful handshake, was
misclassifying as `UNKNOWN` instead of `OK`.

**Fixed** by deriving `handshake_success` from `tls_failure IS NULL`,
matching OONI's own canonical TLS model. **Cross-checked**
against OONI's own live API: 100/100 sampled reclassified rows
confirmed present-and-null in OONI's own raw TLS handshake data, and
all 361 real `BLOCKED` rows system-wide were individually checked --
281/361 (77.8%) agree directly with OONI's own anomaly verdict, and
the remaining 80/361 were each traced to a documented OONI
known-bad-probe-version exclusion, not a genuine disagreement.
""")

st.warning("""
A November 2026 re-check (ADR-0017) found that these 80 measurements had been explained against OONI's records but never excluded from CLIO's counts, and that CLIO's copy of OONI's discard rules was out of date. CLIO now applies OONI's current zero-accuracy rules at both measurement and observation level: 90 of the 361 TLS observations are excluded, and 271 remain classified BLOCKED.
""")

st.info("""
**Psiphon verdicts differ from OONI's by design.** CLIO records a failed Psiphon bootstrap as FAILED (the tool couldn't connect), not as an anomaly. OONI's own scoring counts these as anomalies, so CLIO's Psiphon anomaly rate is lower than OONI's (zero in this data) by design.

**Telegram verdicts differ from OONI's on partial failures.** CLIO flags a Telegram measurement only when the probe reports that every endpoint failed. OONI's scoring also flags partial failures, so it counts 419 more measurements (0.8%) as anomalous in this data, mostly in May and June 2024.

**HTTP connection resets.** A connection reset on a plain `http://` request counts as a blocking signal, as TCP and TLS resets do. A reset on an `https://` request is normally counted once, at the TLS layer; a small number in this data (about 21) show no TLS reset and are not counted as blocking.
""")

st.warning("""
**OONI findings are attributed at Kenya-country grain from probe location
alone (TD-95, Phase 0).** OONI's vantage point is the probe's own network
location -- this pipeline cannot currently distinguish local Kenyan
interference from upstream/transit interference outside Kenya, or from a
destination service's own geoblocking or sanctions-compliance decision.
No existing validation method catches this: it checks classification
agreement, not vantage-point correctness, and both sides of that check
share the same probe.

Every OONI-derived finding on this dashboard should be read as **"observed
as unreachable from this vantage point,"** not as a confirmed claim about
where in the network path the interference occurs. A `path_attribution_state`
column (`UNKNOWN` / `VANTAGE_ONLY`) that would carry this distinction into
the underlying marts is designed but not yet implemented -- see TD-95 for
the full remediation plan.
""")

attribution_footer(["OONI"])

st.divider()


# ============================================================
# FINAL STATEMENT
# ============================================================

st.success("""
This observability framework was designed to prioritize:

• statistical rigor  
• guarding against false positives
• transparent inference logic
• reproducible measurement-derived indicators

Every score, count, and classification shown on this dashboard is computed
at render time from the pipeline's feature, intelligence, and reporting
transformations -- none is a hardcoded value. Scope and grain disclosures
accompany each page's own data and are maintained as the pipeline evolves.
""")
