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
# USING CLIO FINDINGS
# ============================================================

st.subheader("Using CLIO findings: citing and describing them")

st.markdown("""
**How to cite**

"CLIO (Civil Liberties Intelligence Observatory), Samwel Njogu, github.com/Sanjomwa/Civil-Liberties-Intelligence-Observatory, accessed [date]; figures as of the snapshot date shown on the page. Measurements: OONI (Open Observatory of Network Interference), ooni.org, licensed CC BY-NC-SA 4.0 (creativecommons.org/licenses/by-nc-sa/4.0). Changes: OONI measurements aggregated and classified by CLIO."

Findings that use OONI data must carry OONI's attribution, not CLIO's citation alone, and may not be used commercially.

**How to describe a finding**

Say: "OONI measurements from probes on networks in Kenya recorded [what] on [date or week]." Every figure on this dashboard describes what was observed from a probe's network location.

Avoid: "Kenya blocked …", "[operator] blocked …", "high-confidence blocking", "stress reached 100", "CLIO proves …". The confidence badge describes how well the evidence supports a day's label, not the likelihood of blocking. A stress of 100 can be a fixed score (see below), not a measure of severity. A network (ASN) is where a probe measured from, not who blocked.

**What a missing signal means**

No blocking signal on a date means these tests did not record one; it does not show the internet was unaffected. These tests check whether a site or app could be reached; they do not measure speed, so slowdowns (throttling) are not detected. A full shutdown shows up as missing measurements, not as blocking signals. Messaging figures on Protocol Intelligence combine Telegram, WhatsApp and Signal, so a block on one app can be hidden there; check the per-app weekly series.

**How to check a finding yourself**

OONI Explorer (explorer.ooni.org) holds the raw measurements. Search by country (Kenya), test (for example Telegram) and date, and compare. CLIO's own classification can differ from OONI's on some tests; see "Corrections and rule changes" and "Data Sources & Known Limitations" below.

**Responsible use**

CLIO is observational and historical. It does not identify individuals and takes no political stance: it measures signals, not blame. Its outputs are evidence-weighted indicators, not proof of intent or causality. An anomaly alongside a political event does not show that one caused the other; interpret findings with legal context, public incident chronology and independent technical verification.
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
- protocol relationship modeling (not shown on this dashboard)
- lag dependency inference (not shown on this dashboard)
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

For app tests, Telegram, WhatsApp and Signal are combined into one messaging series per protocol and network. A block on one app is therefore diluted by the other apps' measurements at that layer, strongly where the app is a small share: Telegram is about 3% of messaging DNS observations and about 19% of TLS. The weekly series on Weekly Signal by App and the app-block detector are computed per app and are not diluted this way.

On the Network Measurement Profiles page, each network's figure is its blocking-signal rate: blocking signals per 1,000 observations from probes on that network, excluding TCP, pooled across protocols and test families. Bands compare it with the same rate for all of Kenya: High at 5 times or more, Above average at 2 to 5 times, Moderate at 1 to 2 times, Low below that. A network with fewer than 30 observed days or 1,000 observations is labelled Insufficient evidence. The bands were fixed before the rates were computed. They describe measurements, not what any network operator did.
""")

st.divider()


# ============================================================
# CONFIDENCE BADGE
# ============================================================

st.subheader("How the confidence badge is decided")

st.markdown("""
The HIGH / MEDIUM / LOW badge says how well the measurements support the day's state label, including NORMAL_RANGE. It is not the probability that blocking happened.

For one network on one day: HIGH when the sample-quality score is at least 0.80 and the 30-day baseline has at least 21 days of data; MEDIUM when the sample-quality score is at least 0.50 and the baseline has at least 14 days; otherwise LOW. The sample-quality score is a 0–1 mix of the day's measurement count against a target of 30 (half the weight), its observation count against a target of 100 (30%) and the share of results that were not unknown (20%). A network-day is always LOW when the sample is small, the baseline window is sparse or flat, too many results are unknown, or the signal rests on fewer than 3 blocking signals. A first rise from a flat history is MEDIUM. TCP has no badge.

For the national day on Protocol Intelligence: on a protocol-level shift or single-network day, the badge comes from the escalated networks only: HIGH if at least half of their observations are in HIGH-rated rows, MEDIUM if HIGH and MEDIUM rows together reach half, otherwise LOW. An insufficient-data day is always LOW. On other days it comes from the test family that set the state: HIGH if at least 30% of that family's observations are in HIGH-rated rows, MEDIUM if HIGH and MEDIUM rows together reach 15%, otherwise LOW.

A separate 0–1 score, regime_confidence, appears in some charts. It mixes effect size and sample quality and can disagree with the badge; the badge is the figure to cite.
""")

st.divider()


# ============================================================
# RETIRED CORRELATION WORK (ADR-0016)
# ============================================================

st.markdown(
    "Earlier versions of CLIO computed a correlation between protocol "
    "anomalies and a national pressure index built from conflict-event "
    "data. That work was retired (ADR-0016) when the conflict data was "
    "withdrawn, and no page shows it."
)

st.divider()


# ============================================================
# GUARDRAIL THRESHOLDS
# ============================================================

st.subheader("Guardrail Thresholds")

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
# CORRECTIONS AND RULE CHANGES
# ============================================================

st.subheader("Corrections and rule changes")

st.markdown("""
Newest first. Each entry names the public record that describes it in full.

- **2026-12-20 — Network figure replaced (TD-189, ADR-0020).** Network Measurement Profiles now show each network's blocking signals per 1,000 observations compared with the same rate for all of Kenya, replacing a priority score that grew with measurement volume, used a hard-coded per-network prior and was scaled to one network. The old scores and bands are not comparable with the new ones.
- **2026-12-19 — National state split by network count; stress counts rises only (TD-189).** A protocol-level shift now needs two or more networks escalated on the same day; 57 of 66 previously escalated protocol-days had exactly one such network and are now shown as single-network anomalies. A fall below baseline now scores a stress of 0, which changed 2,294 network-day values, all to 0.
- **2026-12-16 — Plain-HTTP connection resets count as BLOCKED (TD-186).** A connection reset on a plain http:// request is now a blocking signal, applied to every past week. Telegram's blocked observations in the weekly series rose from 189 to 1,911 across 2023–2025 (WhatsApp from 392 to 406).
- **2026-11-28 — ACLED data withdrawn (decision log, 2026-11-28).** Content built from ACLED conflict-event data, including the national pressure index and the correlation with it, was withdrawn from the platform; CLIO no longer uses ACLED data.
- **2026-11-22 — OONI zero-accuracy rules applied at both levels (ADR-0017, TD-161).** CLIO now applies OONI's current zero-accuracy rules to whole measurements and to individual observations. 90 of the 361 TLS observations classified BLOCKED are excluded (271 remain), and Signal's ANOMALOUS measurements fell from 1,508 to 362.
- **2026-08-01 — TLS handshake fix (TD-72).** A wrong field path left every TLS handshake's success value empty, so 386,617 of 422,487 TLS observations (91.5%), all successful handshakes, were classified UNKNOWN instead of OK. Fixed; TLS sample-quality and confidence levels rose as a result.
- **2026-08-01 — Retraction: "177 same-day DNS interference signals on 25 June 2024" (TD-68).** The claim was retracted on 2026-07-29: the count came from Signal's own health-check hostname, uptime.signal.org, which is designed to resolve to 127.0.0.1. The classifier was fixed on 2026-08-01, and the corrected count is 0.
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
            "Synthetic (development only; used by no figure)"
        ],
    }),
    use_container_width=True,
    hide_index=True
)

st.warning("""
No figure on this dashboard uses Lumen data.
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
inclusion once a real Lumen export replaces the synthetic development dataset.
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

Every score, count and classification is computed at render time from the
pipeline's transformations; some states carry fixed scores by design (a
first rise from a flat history: 100; an isolated signal: 40). Scope and
grain disclosures accompany each page's own data and are maintained as the
pipeline evolves.
""")

st.caption(
    "Codes such as TD-95 or ADR-0011 refer to public records in the "
    "repository's docs/02-architecture folder."
)
