# ADR-0019: App-block detector v1.1 — exact median, measurable comparators, checked-period validation

**Status:** Accepted, 2026-12-19 (before-and-after figures reviewed: 0 flag and 0 app-specific-flag changes; Telegram's validation status unchanged).
**Related:** ADR-0016 (the episode-based method and detector v1.0), TD-188 (audit Phase 1b-ii, findings P1B2-020 to P1B2-024), TD-184.

## Context

ADR-0016 introduced `features.ooni_app_block_detector_daily` with a rule fixed in advance, changeable only by a new ADR. The Phase 1b-ii audit found four problems with v1.0:

1. **Comparators that could not have been flagged counted as evidence (P1B2-020).** `app_specific_flag` was true when no *other* app was flagged on d−1, d or d+1. An app with no detector row, fewer than 20 scored measurements or fewer than 14 baseline days could not have been flagged, yet it counted as "not flagged". During the first Kenya Telegram block (2023-11-08 to 11-24) Signal had no detector row, so the separation rested on WhatsApp alone, and nothing in the table said so.
2. **The "median" was approximate (P1B2-022).** The baseline was `APPROX_QUANTILES(r, 2)[OFFSET(1)]`. It differs from the exact median on 515 of 2,159 rows, by up to 0.1257, and changed no flag.
3. **The validation seed was joined without its period (P1B2-023).** The join to `features.detector_validation_v1` used `test_name` and `iso2` only, ignoring `checked_from` and `checked_to`, and the seed had no uniqueness check on (test_name, iso2).
4. **Two counts were stated imprecisely (P1B2-024).** The header and the seed said the Telegram check flagged both documented blocks "from their first day". ADR-0016 said Signal had 4 app-specific days. The data show:

   | Block | Documented start | OONI Telegram measurements | First detector flag |
   |---|---|---|---|
   | KE-2023-01 | 2023-11-08 | every day (e.g. 41 scored on 11-07, 70 on 11-08) | 2023-11-08 |
   | KE-2024-02 | 2024-11-01 (earliest reported; OONI's finding gives 7 Nov) | every day from at least 2024-10-28; 1–4 Nov at ANOMALOUS rates 0.74%, 0%, 0%, 0% | 2024-11-05 (16 of 105 ANOMALOUS); 11-06 not flagged (0 of 114); flagged every day 11-07 to 11-27 |

   The 2023 block is flagged from its documented first day; the 2024 block is not. Neither is flagged on every day (2023: not 11, 12 or 18 Nov). Signal has 4 flagged days, of which 3 are app-specific (2025-04-20 is not, because WhatsApp is flagged the same day).

## Decision

Detector v1.1 (`detector_version = 'v1.1'`):

1. **Exact median.** The baseline is `PERCENTILE_CONT(r, 0.5)` over the same baseline days (d−35 to d−8, n_scored ≥ 20). BigQuery allows `PERCENTILE_CONT` only as an analytic function, so it is computed `OVER (PARTITION BY d, test_name)` over the joined baseline rows and collapsed with `ANY_VALUE` in the `GROUP BY`.
2. **Measurable comparators.** A test is *measurable* on a day when it has a detector row with n_scored ≥ 20 and baseline_days ≥ 14. For each (d, test_name), `comparators_measurable` (0–2) counts the other two apps measurable on at least one of d−1, d, d+1, and `comparators_measurable_tests` lists them (sorted, comma-separated, empty when none). `app_specific_flag` = `flag` AND no other app flagged on d−1..d+1 AND `comparators_measurable >= 1`.
3. **Validation within the checked period.** The seed joins only when `measurement_date` lies between `checked_from` and `checked_to`; outside it a row is `unchecked`. The seed asset gains a custom check that (test_name, iso2) is unique.
4. **Wording.** The header and the seed's `evidence` text state the dates above, not "from their first day". The header also says `r_anomalous_or_failed` equals `r_anomalous` for these three apps, which have no FAILED verdicts in this data.

Everything else in the v1.0 rule (thresholds, window, gap, z formula) is unchanged.

## Consequences

- **Projection (read-only, 2026-12-19, before the rebuild).** v1.0 recomputed from current inputs matched the live table on all 2,159 rows (flags, app-specific flags and rounded baselines), so there was no input drift. v1.1 against v1.0: 2,159 rows each; exact and approximate medians differ on 515 rows (max 0.1257); **0 `flag` changes and 0 `app_specific_flag` changes**. Flags / app-specific flags, unchanged: Telegram 42 / 39, WhatsApp 13 / 9, Signal 4 / 3.
- Comparators measurable, by test (rows with 0 / 1 / 2): Signal 18 / 0 / 635, Telegram 20 / 266 / 467, WhatsApp 20 / 266 / 467. No flagged row has 0 measurable comparators, which is why the new condition changes no flag today. Every Telegram flag in the 2023 block has exactly one measurable comparator (WhatsApp); every Telegram flag in the 2024 block has two.
- **Telegram's `validation_status` stays `checked_ke_2023_2025`.** It was earned by a v1.0 run; v1.1 reproduces v1.0's Telegram flags and app-specific flags exactly. All detector rows fall inside the checked period (2023-06-09 to 2025-06-30), so no row changes status.
- **Signal count correction.** ADR-0016's "Signal (4 days)" is the number of flagged days; the app-specific count is 3. WhatsApp's 9 is the app-specific count (13 flagged).
- A later change to any part of the rule needs another ADR. The new condition can bind in data with sparser comparators (another country, or a period when only one app is measured): there an isolated app flag becomes non-app-specific instead of app-specific by default.
