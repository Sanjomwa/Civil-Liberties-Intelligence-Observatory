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

For app tests, Telegram, WhatsApp and Signal are combined into one messaging series per protocol and network. A block on one app is therefore diluted by the other apps' measurements at that layer, strongly where the app is a small share: Telegram is about 3% of messaging DNS observations, about 19% of TLS and about 73% of HTTP. The weekly series on Weekly Signal by App and the app-block detector are computed per app and are not diluted this way.

On the Network Measurement Profiles page, each network's figure is its blocking-signal rate: blocking signals per 1,000 observations from probes on that network, excluding TCP, pooled across protocols and test families. The page compares it with the same rate for all of Kenya and shows the ratio as a range: 5 times or more, 2 to 5 times, 1 to 2 times, or below it. A network with fewer than 30 observed days or 1,000 observations is labelled "Not enough tests to say". The ranges were fixed before the rates were computed. They describe measurements, not what any network operator did. Failed requests that aren't counted as blocking signals add nothing to the rate. They are shown beside it, with the worst week for a single app, because a network can have few blocking signals and still have had weeks in which most requests to one app failed.
""")

st.divider()


# ============================================================
# CONFIDENCE BADGE
# ============================================================

st.subheader("How the confidence badge is decided")

st.markdown("""
The HIGH / MEDIUM / LOW badge says how well the measurements support the day's state label, including NORMAL_RANGE. It is not the probability that blocking happened.

For one network on one day: HIGH when the sample-quality score is at least 0.80 and the 30-day baseline has at least 21 days of data; MEDIUM when the sample-quality score is at least 0.50 and the baseline has at least 14 days; otherwise LOW. The sample-quality score is a 0–1 mix of the day's measurement count against a target of 30 (half the weight), its observation count against a target of 100 (30%) and the share of results that were not unknown (20%). A network-day is always LOW when the sample is small, the baseline has too few days, too many results are unknown, or the signal is an isolated one of fewer than 3 blocking signals. A quiet day after a completely flat history isn't lowered for that. A first rise from a flat history is MEDIUM. TCP has no confidence level; its badge reads NOT_APPLICABLE.

For the national day on Protocol Intelligence: on a protocol-level shift or single-network day, the badge comes from the escalated networks only: HIGH if at least half of their observations are in HIGH-rated rows, MEDIUM if HIGH and MEDIUM rows together reach half, otherwise LOW. An insufficient-data day is always LOW. On other days it comes from the test family that set the state: HIGH if at least 30% of that family's observations are in HIGH-rated rows, MEDIUM if HIGH and MEDIUM rows together reach 15%, otherwise LOW.

A separate 0–1 score, regime_confidence, is charted on Protocol Intelligence as the evidence score. It mixes effect size and sample quality and can disagree with the badge; the badge is the figure to cite.
""")

st.divider()


# ============================================================
# DEFINITIONS FOR REPRODUCTION
# ============================================================

st.subheader("Definitions for reproduction")

with st.expander("Formulas, thresholds and sources"):
    st.markdown("""
Each definition below gives the formula, the thresholds with their units, and the source file in the public repository. Values are those of the pipeline as published; if they change, this section and 'Corrections and rule changes' are updated together.

Line numbers refer to commit 6c0bb3f of the public repository; the SQL files they cite are unchanged at e368436, except asn_behavior_profile_mart.sql, whose line numbers refer to its version 9 at commit 1070b11.

**Signal rate** (one network, one protocol, one test family, one day)

The confidence-weighted share of the day's observations that are blocking signals. Observations set aside upstream by OONI's zero-accuracy rules are not counted.

- Formula: `signal_rate = SUM(confidence_score of blocking-signal observations, a missing score counted as 0) / COUNT(observations)`
- Units: a share between 0 and 1.
- Source: `Bruin/assets/features/protocol_daily_signals.sql:351-354` (`confidence_weighted_interference`) and `:458` (`signal_rate`).

**30-day baseline and z-score**

The baseline is the plain mean of the signal rate on the same network, protocol and test family over the 30 calendar days before the day, the day itself excluded. Days with no measurements are not counted. The z-score divides the day's difference from that baseline by a spread that cannot fall below a floor.

- Baseline: `baseline_signal_rate_30d = AVG(signal_rate)` over `RANGE BETWEEN 30 PRECEDING AND 1 PRECEDING` (days); `baseline_days_30d` is the number of those days with data. A 90-day window (`90 PRECEDING AND 1 PRECEDING`) is computed the same way.
- Spread: `s = GREATEST(COALESCE(sd_30 if above 1e-9, sd_90 if above 1e-9, 0), 0.0005)`, where `sd_30` and `sd_90` are sample standard deviations (`STDDEV_SAMP`) of the signal rate over the 30-day and 90-day windows.
- z-score: `signal_zscore_30d = (signal_rate - baseline_signal_rate_30d) / s`, signed, in standard deviations.
- Thresholds: spread floor 0.0005 and equality tolerance 1e-9, both in signal-rate units.
- Source: `Bruin/assets/features/protocol_daily_signals.sql:278-286` (thresholds), `:466-487` (windows), `:489-501` (spread), `:566-570` (z-score).

**Data-quality flags** (one network, one protocol, one test family, one day)

- Low sample: `measurement_count < 5` (measurements that day). Source `Bruin/assets/features/protocol_daily_signals.sql:280`, `:582`.
- Sparse window: `baseline_days_30d < 7` (days with data in the 30-day window). Source `:281`, `:583`.
- Zero variance: at least 2 days with data in the 30-day window, the 30-day and 90-day standard deviations both missing or at most 1e-9, and the day's signal rate differing from the 30-day baseline by more than 1e-9. Source `:502-510`.
- Onset from a flat history: zero variance, and the signal rate above the 30-day baseline by more than 1e-9. Source `:585-588`.
- High unknown share: `unknown_rate_for_flags >= 0.50`, where `unknown_rate_for_flags = (UNKNOWN observations - messaging timeouts) / observations`. For app tests (test family messaging), HTTP and DNS timeouts are not counted as unknown. Source `:327-331`, `:452-455`, `:589`.
- Sample-quality score (used by the confidence badge), between 0 and 1: `LEAST(1, 0.50 * LEAST(1, measurements / 30) + 0.30 * LEAST(1, observations / 100) + 0.20 * (1 - unknown_rate_for_flags))`. Source `:576-581`.

**Network-day labels** (one network, one protocol, one test family, one day)

The rules are tested in this order; the first that applies sets the label. `z` is `signal_zscore_30d`; blocking signals are that network-day's own count of blocking-signal observations (`blocking_signal_events`).

1. TCP: `NO_BLOCKING_STATE_MEASURABLE`.
2. Sparse window: `INSUFFICIENT_BASELINE`.
3. Low sample: `LOW_SAMPLE`.
4. Onset from a flat history with at least 3 blocking signals: `ONSET_FROM_FLAT_BASELINE`.
5. Onset from a flat history with fewer: `ISOLATED_SIGNAL`.
6. Zero variance: `ZERO_VARIANCE`.
7. No z-score: `INVALID_STATISTICS` (defensive; no row reaches it).
8. `z >= 2` with fewer than 3 blocking signals: `ISOLATED_SIGNAL`.
9. `z >= 3`: `SEVERE_ELEVATION`.
10. `z >= 2`: `ELEVATED`.
11. `z <= -2`: `BELOW_BASELINE`.
12. Otherwise: `NORMAL_RANGE`.

Thresholds: ELEVATED at a z-score of 2, SEVERE_ELEVATION at 3 (standard deviations); at least 3 blocking-signal observations for ELEVATED, SEVERE_ELEVATION and ONSET_FROM_FLAT_BASELINE. Source: `Bruin/assets/intelligence/protocol_signal_regimes.sql:95-104` (thresholds), `:127-146` (rules); `Bruin/assets/features/protocol_daily_signals.sql:319` (`blocking_signal_events`).

**Stress score** (0 to 100, one network-day)

- Statistically valid network-days (not TCP, sparse window, low sample or zero variance, and with a z-score): `LEAST(100, 100 * GREATEST(z, 0) / 5)`. It reaches 100 at a z-score of 5, and a fall below baseline scores 0: the score counts rises only.
- `ONSET_FROM_FLAT_BASELINE`: a fixed 100.
- `ISOLATED_SIGNAL`: a fixed `100 * 2 / 5 = 40`.
- TCP, and any other network-day that is not statistically valid: no score.
- Source: `Bruin/assets/intelligence/protocol_signal_regimes.sql:106-117` (statistically valid), `:161-177` (score).

The national day's stress on Protocol Intelligence is the highest stress among the network-days that set the day's state: on an ELEVATED, SEVERE_ELEVATION or single-network day, the escalated network-days of the test family that set it; on other days, that family's network-days that are neither escalated nor `ISOLATED_SIGNAL`. Source: `Bruin/assets/reporting/protocol_interference_trends_mart.sql:297-305`, `:470-475`.

**National protocol-day state** (one protocol, one day; shown on Protocol Intelligence)

Network-days count as escalated when labelled `SEVERE_ELEVATION`, `ELEVATED` or `ONSET_FROM_FLAT_BASELINE`. For each test family, four shares of the family's observations are computed, each weighting network-days by their observation count:

- severe share: observations in `SEVERE_ELEVATION` network-days;
- elevated share: observations in escalated network-days;
- insufficient share: observations in `LOW_SAMPLE`, `ZERO_VARIANCE`, `INSUFFICIENT_BASELINE` or `INVALID_STATISTICS` network-days;
- below-baseline share: observations in `BELOW_BASELINE` network-days.

`ISOLATED_SIGNAL` is in none of these shares. Across families the highest severe, elevated and below-baseline share is used, and the lowest insufficient share. The rules are tested in this order:

1. Every family's observations all in `NO_BLOCKING_STATE_MEASURABLE` network-days: `NO_BLOCKING_STATE_MEASURABLE`.
2. Severe share at least 0.01: `SEVERE_ELEVATION`.
3. Elevated share at least 0.02: `ELEVATED`.
4. Insufficient share at least 0.50 in every family: `INSUFFICIENT_DATA`.
5. Below-baseline share at least 0.02: `BELOW_BASELINE`.
6. Otherwise: `NORMAL_RANGE`.

A `SEVERE_ELEVATION` or `ELEVATED` day keeps that state only when the test family that set it (the family with the highest share for that state, ties to the larger observation count) has 2 or more escalated networks that day; with exactly 1 it is `SINGLE_NETWORK_ANOMALY`. Units: shares between 0 and 1 of a family's observations; network counts in distinct networks (ASNs). Source: `Bruin/assets/reporting/protocol_interference_trends_mart.sql:147-174` (thresholds), `:221-240` (escalated), `:246-309` (shares and network counts), `:384-440` (roll-up and rules), `:442-462` (network-count split).

**Confidence badge**

See "How the confidence badge is decided" above. Source: `Bruin/assets/intelligence/protocol_signal_regimes.sql:196-212` (network-day) and `Bruin/assets/reporting/protocol_interference_trends_mart.sql:326-355`, `:476-484` (national day).

**Weekly series** (one app test, one week; shown on Weekly Signal by App)

- Week: seven days from a Saturday, `DATE_TRUNC(measurement_date, WEEK(SATURDAY))`.
- Anomalous rate: `ANOMALOUS measurements / measurements with a verdict`. Measurements with no verdict, including those set aside by OONI's zero-accuracy rules, are left out; FAILED measurements stay in the denominator.
- Blocked rate: `BLOCKED observations / observations`, across all protocol layers of the test. Observations set aside by OONI's zero-accuracy rules are left out of both.
- 12-week z-score: `(rate - mean rate of the 12 weeks before) / GREATEST(sample standard deviation of those weeks, 0.0005)`, a missing deviation counted as 0, over `RANGE BETWEEN 84 PRECEDING AND 1 PRECEDING` (days), so a missing week shortens the window. Computed for each rate.
- Sparse-baseline flag: fewer than 7 weeks with data in the 12-week window.
- Low-sample flag: fewer than 5 scored measurements in the week (anomalous rate) or fewer than 5 observations (blocked rate).
- Source: `Bruin/assets/features/ooni_weekly_signals.sql:209-217` (thresholds), `:219-268` (rates), `:270-306` (window and spread), `:322-341` (z-scores and flags).

**Network blocking-signal rate and ranges**

See the paragraph beginning "On the Network Measurement Profiles page" under "Rolling Baseline Windows" above. Source: `Bruin/assets/reporting/asn_behavior_profile_mart.sql:281-301` (bands and evidence minimums), `:341-354` (country rate), `:686-690` (network rate), `:703-738` (ratio and band).

**Onsets early in the data.** The data begins on 1 June 2023; earlier OONI measurements were not ingested. A first rise from a flat history in June or July 2023 is therefore measured against at most the weeks since the data began, not against the network's full history. For example, the peak stress of 100 on 29 June 2023 (http) is one network's onset against a 28-day history that starts on the data's first day.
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
        "Zero variance rejection",
        "Sparse baseline rejection",
        "Low sample suppression",
        "Minimum blocking-signal observations for ELEVATED / SEVERE"
    ],
    "Threshold": [
        "30-day and 90-day baseline standard deviations both at most 1e-9 (signal-rate units), with 2+ days of data in the 30-day window, and the day's rate more than 1e-9 from the 30-day baseline (zero_variance_flag, protocol_daily_signals.sql). A rise on such a day is labelled ONSET_FROM_FLAT_BASELINE or ISOLATED_SIGNAL instead",
        "7+ days with data in the 30-day baseline window (min_baseline_days_30d, protocol_daily_signals.sql)",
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

st.markdown("**Protocol-day states (national, shown on Protocol Intelligence)**")

protocol_day_states = pd.DataFrame({
    "State": [
        "NORMAL_RANGE",
        "ELEVATED",
        "SEVERE_ELEVATION",
        "SINGLE_NETWORK_ANOMALY",
        "INSUFFICIENT_DATA",
        "BELOW_BASELINE",
        "NO_BLOCKING_STATE_MEASURABLE"
    ],
    "Meaning": [
        "No test family reaches a severe, elevated, insufficient-data or below-baseline share",
        "Escalated network-days hold at least 0.02 of a test family's observations, with 2+ escalated networks in that family",
        "SEVERE_ELEVATION network-days hold at least 0.01 of a test family's observations, with 2+ escalated networks in that family",
        "Exactly one network escalated on the day; not evidence of a protocol-wide change",
        "In every test family, at least 0.50 of the observations are in network-days with too little evidence",
        "BELOW_BASELINE network-days hold at least 0.02 of a test family's observations",
        "TCP: a block can only appear as a timeout, recorded as a connection failure, so this layer cannot register interference"
    ]
})

st.dataframe(
    protocol_day_states,
    use_container_width=True,
    hide_index=True
)

st.markdown("**Network-day labels (one network on one day; they feed the national state)**")

network_day_labels = pd.DataFrame({
    "Label": [
        "NORMAL_RANGE",
        "ELEVATED",
        "SEVERE_ELEVATION",
        "BELOW_BASELINE",
        "ONSET_FROM_FLAT_BASELINE",
        "ISOLATED_SIGNAL",
        "INSUFFICIENT_BASELINE",
        "LOW_SAMPLE",
        "ZERO_VARIANCE",
        "INVALID_STATISTICS",
        "NO_BLOCKING_STATE_MEASURABLE"
    ],
    "Meaning": [
        "z-score between -2 and 2",
        "z-score 2 or more (below 3), with 3+ blocking-signal observations",
        "z-score 3 or more, with 3+ blocking-signal observations",
        "z-score -2 or less",
        "First day a normally flat series rises, with 3+ blocking-signal observations (medium confidence)",
        "z-score 2 or more, or a first rise from a flat history, resting on fewer than 3 blocking-signal observations (low confidence)",
        "Fewer than 7 days with data in the 30-day baseline window",
        "Fewer than 5 measurements that day",
        "A fall from a flat 30-day and 90-day history",
        "No z-score. Defensive; no row reaches it",
        "TCP: a block can only appear as a timeout, recorded as a connection failure, so this layer cannot register interference"
    ]
})

st.dataframe(
    network_day_labels,
    use_container_width=True,
    hide_index=True
)

st.caption(
    "The same names (for example ELEVATED) are used at both levels; a "
    "protocol-day is ELEVATED or SEVERE only when two or more networks are "
    "escalated on the same day."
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
# VALIDATION STATUS
# ============================================================

st.subheader("Validation status")

st.markdown("""
**Checked against an outside reference**

- **DNS canary (TD-68).** The claim of DNS interference signals on 25 June 2024 was compared with OONI's public measurement API. The signals came from Signal's health-check hostname, uptime.signal.org, which is designed to resolve to 127.0.0.1, and OONI's Signal-test author confirmed that such results are normal. Result: the claim was retracted; the corrected count is 0.
- **TLS handshake fix (TD-72; decision log, 1 August 2026).** CLIO's TLS results were compared with OONI's raw measurements through OONI's public API. Result: 100 of 100 sampled reclassified observations matched OONI's raw handshake data; of the 361 TLS observations then classified BLOCKED, 281 agreed with OONI's anomaly flag, and OONI's scoring gave the other 80 zero accuracy. In November 2026 CLIO adopted OONI's current zero-accuracy rules (ADR-0017), which now exclude 90 of the 361.
- **OONI agreement check (ADR-0013, TD-100).** Compares CLIO's per-measurement verdicts for Signal, WhatsApp, Telegram and Psiphon with OONI's published classification, fetched from OONI's public API: a fixed panel of 144 measurements plus a rotating sample. It runs only when started by hand; it has no schedule. OONI's classification shares CLIO's vantage point, so a disagreement is a prompt to investigate, not proof that CLIO is wrong. Its first audits led to fixes for WhatsApp (TD-105) and found Telegram in agreement on 47 of 47 matched measurements (TD-101).
- **Zero-accuracy rules (ADR-0017).** CLIO's rules for setting aside unreliable measurements are taken from OONI's current scoring code, pinned to a commit. OONI's stored per-measurement scores are used as a check; the known disagreement (three Signal measurements with no stored score) is recorded.
- **Documented differences from OONI's scorer.** Psiphon (TD-125): CLIO records a failed bootstrap as FAILED where OONI's scorer reports an anomaly, 863 measurements; kept by decision. Telegram (TD-185): CLIO flags a test when Telegram's website failed, or when all connections or all web requests to its servers failed. OONI's rule also flags tests in which only some servers failed. It flags 2,768 of 50,905 scored tests; CLIO flags 2,349. The 419 extra ones are all partial failures, and there are none the other way.

**Not independently validated**

- the stress score, including its fixed values for onsets and isolated signals;
- the network-day thresholds (the z-score cut-offs, the minimum of 3 blocking signals, the minimum baseline days and measurements, the spread floor);
- the 2-network rule for a national shift, and the share thresholds of the national state;
- the confidence-badge thresholds;
- the weekly z-scores and their flags;
- the network blocking-signal rates and their ranges;
- DNSCheck verdicts: OONI has no scorer for this test, so the agreement check cannot compare them (ADR-0013).

Internal consistency checks (row counts, before-and-after comparisons, contract tests) confirm that the pipeline does what its code says; they do not show that its thresholds are right.
""")

st.divider()


# ============================================================
# CORRECTIONS AND RULE CHANGES
# ============================================================

st.subheader("Corrections and rule changes")

st.markdown("""
Newest first. Each entry names the public record that describes it in full.

- **2026-12-31 — Descriptions corrected after an audit of these pages (TD-192).** The pages said that CLIO flags a Telegram test only when every endpoint failed. The website alone is enough, and was the reason for most flags. They gave the difference from OONI as 0.8%, which is the share of all tests; OONI flags 17.8% more tests than CLIO. The per-app panel showed whole months under the dates chosen. The network page didn't say that some rates come mostly from a DNS resolver test. No measurement or classification changed.
- **2026-12-31 — Signal version 0.2.2 left out by date only (TD-102, ADR-0017).** CLIO used to leave out every failed test of this version, so a real failure could not show in it. Now it leaves out only tests that started after 6 November 2023, 16:00 UTC, when Signal was shutting down an old server; OONI's own rules still apply. Five more tests are counted as ANOMALOUS (362 → 367), and Signal's line changes in four weeks between June and September 2023.
- **2026-12-24 — Failed requests shown on the network page (TD-190).** The page now shows failed requests that aren't counted as blocking signals. The labels High, Above average, Moderate and Low were replaced by the ratio itself. The rates have not changed.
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
`legal_pressure_is_synthetic` have been removed from the tables.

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
count is now correctly 0. Of 50,236 DNS answers with a private or
reserved address recorded in the whole data, 49,883 (99.3%) came from
`uptime.signal.org`. The other 353 (340 in WhatsApp tests, 13 in
Telegram tests) came from other hosts and still count as blocking
signals. In another 9,046 lookups, all in dnscheck, the probe reported
such an address as an error and recorded no answer; these count as
blocking signals too. The retraction holds across the entire Finance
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
A November 2026 re-check (ADR-0017) found that these 80 observations had been explained against OONI's records but never excluded from CLIO's counts, and that CLIO's copy of OONI's discard rules was out of date. CLIO now applies OONI's current zero-accuracy rules at both measurement and observation level: 90 of the 361 TLS observations are excluded, and 271 remain classified BLOCKED. The August and November figures (80 and 90 of 361) come from different checks: the first traced disagreements to OONI's known-bad-probe rules as they stood in August 2026, the second applies OONI's current zero-accuracy rules (ADR-0017).
""")

st.info("""
**Psiphon verdicts differ from OONI's by design.** CLIO records a failed Psiphon bootstrap as FAILED (the tool couldn't connect), not as an anomaly. OONI's own scoring counts these as anomalies, so CLIO's Psiphon anomaly rate is lower than OONI's (zero in this data) by design.

**Telegram verdicts differ from OONI's on partial failures.** Telegram (TD-185): CLIO flags a test when Telegram's website failed, or when all connections or all web requests to its servers failed. OONI's rule also flags tests in which only some servers failed. It flags 2,768 of 50,905 scored tests; CLIO flags 2,349. The 419 extra ones are all partial failures, and there are none the other way.

**HTTP connection resets.** A connection reset on a plain `http://` request counts as a blocking signal, as TCP and TLS resets do. A reset on an `https://` request is normally counted once, at the TLS layer; a small number in this data (17, leaving out tests that OONI's zero-accuracy rules set aside) show no TLS reset and are not counted as blocking.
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

Every score, count and classification comes from the pipeline's tables. The
tables are rebuilt by hand, and each page that reads them shows when. Some
states carry fixed scores by design (a first rise from a flat history: 100;
an isolated signal: 40). Scope and
grain disclosures accompany each page's own data and are maintained as the
pipeline evolves.
""")

st.caption(
    "Codes such as TD-95 or ADR-0011 refer to public records in the "
    "repository's docs/02-architecture folder."
)
