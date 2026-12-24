# ADR-0020: ASN blocking-signal rate and retirement of coupling from the ASN page

**Status:** Accepted, 2026-12-20 (before-and-after figures reviewed by the maintainer).
**Related:** TD-189 (audit Phase 1c, findings P1C-006, P1C-007, P1C-011, P1C-013, P1C-021 to P1C-024); TD-95 (the ASN is where probes measured from, not where interference happened); TD-166, TD-167 (ASN mart tie-breaks).

## Context

`reporting.asn_behavior_profile_mart` (v7_1) gave each network a score and a band:

`behavioral_priority_score = ROUND(ROUND(nws × LN(1 + total_blocked_events) × maturity, 4) × sensitivity × (1 + 0.02 × coupled_rows), 4)`

The Phase 1c audit found:

1. **The scale depended on one network (P1C-021).** `nws` is the ASN's `avg_weighted_blocking` divided by the highest value across all ASNs. AS327945, with 73 observed days (9.6% coverage), set that maximum; leaving that one network out changes 6 displayed bands.
2. **The score grew with volume, not rate (P1C-021).** `LN(1 + blocked events)` rises with the number of measurements on a network, whatever its blocking rate.
3. **An unsourced prior (P1C-021).** `sensitivity` was a hard-coded per-ASN value in `marts.dim_asn` (`censorship_sensitivity_score`) with no stated source.
4. **Underived bands (P1C-021).** The thresholds 1.00 / 0.35 / 0.05 had no derivation.
5. **An unweighted mean (P1C-022).** `avg_weighted_blocking` is a plain mean over protocol × test family × day rows, so a row with 1 observation counts the same as one with 5,000. Weighting by observations changes 3 of the 5 displayed non-STABLE bands.
6. **Coupling is not a tested relationship (P1C-006, P1C-007, P1C-011, P1C-013).** "Coupled" means the strongest of up to 10 candidate lagged correlations of unsigned anomaly scores (|z|) in a 31-day window reached 0.4. Because the scores are unsigned, a fall and a rise count as moving together. There is no significance test, the windows overlap from day to day, and the paired protocols can come from the same measurements. The score multiplied by `1 + 0.02 × coupled_rows`, and the ASN page showed coupled and isolated "escalation days" (in fact row counts).

## Decision

1. **The network's figure is a measurement-only rate.** For each ASN:
   `blocking_signal_rate_per_1000 = 1000 × SUM(blocking_signal_events) / SUM(observation_count)`
   over the ASN's non-TCP rows in `features.protocol_daily_signals`, pooled across protocols and test families. TCP is left out because it has no blocking state measurable. There is no prior, no volume term, no maturity multiplier and no coupling term.
2. **Comparison with the country.** The same formula over every non-TCP row for the country, all networks together, gives `kenya_blocking_signal_rate_per_1000`. `rate_vs_kenya` is the network's rate divided by it.
3. **Fixed bands and evidence minimums.** `score_band` is `INSUFFICIENT_EVIDENCE` when the network has fewer than 30 observed non-TCP days (distinct dates with a non-TCP row whose `observation_count` is above 0) or fewer than 1,000 non-TCP observations. Otherwise it is `HIGH` at 5 or more times the country rate, `ELEVATED` at 2 or more, `MODERATE` at 1 or more, and `LOW` below. These thresholds and minimums were fixed before any rate was computed, and are not to be tuned to the results; changing them needs a new ADR.
   Display note (2026-12-20): the ELEVATED band is labelled 'Above average' on the page, to avoid confusion with the regime state ELEVATED; the stored value is unchanged.
   Display note (2026-12-24, TD-190): the page labels now state the ratio to the country rate ('5× the Kenya rate or more', '2–5× the Kenya rate', '1–2× the Kenya rate', 'Below the Kenya rate', 'Not enough tests to say'); this replaces the 'Above average' label above. The stored values, thresholds and rates are unchanged.
4. **Coupling is retired from the score and the page.** The coupling term is removed from the ASN figure, and the "Escalation Relationship Profile" chart and its definitions are removed from the Network Measurement Profiles page. `intelligence.protocol_lag_relationships` and `intelligence.protocol_relationships` are kept, with their Low findings fixed (P1C-008 to P1C-010, P1C-012), but their coupling states are not shown on any page.
5. **Removed columns.** `behavioral_priority_score`, `behavioral_class`, `maturity_adjusted_signal`, `normalized_weighted_signal`, `censorship_sensitivity_score`, `censorship_intensity_tier` and `summary_insight` leave the mart. `coupled_escalation_days` and `isolated_escalation_days` stay, described as row counts that are not displayed.
6. **Display fields are never NULL (P1C-024).** `display_asn` falls back to `'AS' || asn` (or `'Unknown ASN'`) and `network_class` to `'UNCLASSIFIED'` when `marts.dim_asn` has no entry, and a custom check fails the build if either is NULL or `score_band` is outside its five values.

## Consequences

- The previous score and bands are not comparable with the new ones. The labels on the page changed with them ("Blocking signals per 1,000 observations", "Compared with Kenya", "Rate band").
- `marts.dim_asn.censorship_sensitivity_score` is no longer read by the mart. It stays in `dim_asn` unchanged.
- The coupling states remain in `intelligence.protocol_relationships` (`intelligence_state`) for reference. Anyone reading them should know they rest on unsigned, untested, overlapping-window correlations.
- The rate pools test families and protocols, so it inherits the messaging dilution described on the Methodology page: one blocked app is diluted by the other apps' measurements.
- The rate describes measurements from probes on a network. It does not show what any network operator did (TD-95).
