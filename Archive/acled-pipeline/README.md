# ACLED pipeline (archived, inert)

**Status: retired in November 2026. This code does not run. It holds no ACLED data.**

## What this was

CLIO's ACLED chain. It ran ACLED's weekly aggregated export through ingest, staging and event classification to weekly pressure signals and a stateful weekly regime engine ("path A"). It also built a daily composite pressure index ("path B", `fact_country_pressure_daily`) and the reporting marts and dashboard pages that read from it. The archive also holds the backfill and steady-state drivers for the regime engine, and the ACLED input path of the LLM report-writer prototype.

## File map

Paths are relative to this folder. Each file's original location is in brackets.

**`bruin-assets/`** (from `Bruin/assets/`, same subfolders):

| File | Asset | Role |
|---|---|---|
| `ingest/raw_acled_aggregated.py` | `raw.acled_conflict_events` | ACLED export ingest |
| `load/acled_conflict_events.py` | `load.acled_conflict_events_to_gcs` | GCS load |
| `staging/stg.acled_conflict_events.sql` | `stg.acled_conflict_events` | staging (external tables) |
| `intermediate/int.acled_event_classification.sql` | `int.acled_event_classification` | event classification |
| `features/acled_pressure_signals.sql` | `features.acled_pressure_signals` | weekly z-score signals |
| `intelligence/acled_pressure_regimes_precondition.sql` | `intelligence.acled_pressure_regimes_precondition_check` | one-week execution guard (TD-04) |
| `intelligence/acled_pressure_regimes.sql` | `intelligence.acled_pressure_regimes` | stateful weekly regime engine (path A), formerly under an architecture freeze |
| `intelligence/country_initialization_status.sql` | `intelligence.country_initialization_status` | backfill lock and checkpoint table |
| `intelligence/intelligence.country_readiness.sql` | `intelligence.country_readiness` | readiness view |
| `intelligence/ooni_acled_lag_correlation.sql` | `intelligence.ooni_acled_lag_correlation` | OONI against regime lag correlation |
| `marts/facts/fact_country_pressure_daily.sql` | `marts.fact_country_pressure_daily` | daily composite pressure index (path B) |
| `reporting/political_stress_windows_mart.sql` | `reporting.mart_political_stress_windows` | stress windows |
| `reporting/protocol_repression_correlation_mart.sql` | `reporting.protocol_repression_correlation_mart` | rolling correlation (retired by ADR-0016) |
| `reporting/mart_pressure_attribution_daily.sql` | `reporting.mart_pressure_attribution_daily` | ADR-0006 daily decomposition |
| `reporting/mart_pressure_attribution_conflict_drivers.sql` | `reporting.mart_pressure_attribution_conflict_drivers` | ADR-0006 conflict layer |
| `reporting/mart_pressure_attribution_platform_drivers.sql` | `reporting.mart_pressure_attribution_platform_drivers` | ADR-0006 platform layer (not ACLED; see below) |
| `reporting/mart_pressure_attribution_ooni_daily.sql` | `reporting.mart_pressure_attribution_ooni_daily` | ADR-0006 OONI layer (not ACLED; see below) |
| `reporting/validate_pressure_attribution_contracts.py` | `reporting.validate_pressure_attribution_contracts` | contract checks on the four ADR-0006 marts |

**`scripts/`** (from `Bruin/scripts/`):

- `historical_initializer/backfill_acled_pressure_regimes.py`: sequential regime backfill.
- `steady_state/run_acled_regime_week.py`: single-week steady-state driver (TD-38).
- `diagnostics/td136_shadow_diff.sql`: TD-136 acceptance query.

**`streamlit/`** (from `streamlit/`):

- `pages/protocol_repression_correlation_engine.py`, `pages/finance_bill_2024_incident_report.py`, `pages/pressure_attribution.py`: the three withdrawn dashboard pages.
- `content_flags.py`: the `ACLED_CONTENT_ENABLED` switch used during the November 2026 withdrawal, before this archive.

**`tests/`** (from `tests/`):

- `test_acled_pressure_regimes_golden.py`: golden-file drift check (TD-08). Its fixtures were deleted from the repository in November 2026.
- `test_acled_pressure_signals_shadow_gate.py`: TD-136 shadow-column acceptance tests.

**`llm_report_writer/`** (from `llm_report_writer/`):

- `bigquery_lookup.py`, `run_live_windows.py`, `deterministic_analysis.py`, `run_report.py`, `run_baseline_comparison.py`: the report-writer prototype's ACLED-backed lookups and entry points. The source-agnostic checkers (`claim_check.py`, `completeness_check.py`, `template_writer.py` and others) stay live in `llm_report_writer/`, awaiting a non-ACLED rebuild.

Some functions and blocks were deleted from files that stay live rather than moved here: the ACLED query functions in `streamlit/services/marts.py`, the ACLED attribution block in `streamlit/components/trust.py`, the flag-gated sections of the Welcome, National Stress Observatory and Methodology pages, and eight skipped tests in `llm_report_writer/tests/`. Git history keeps them.

## Status

ACLED's notice reached CLIO on 27 November 2026. ACLED content was withdrawn from the dashboard, tests and docs in commits `c878c2f`, `4473e34`, `86509e1`, `eaead2e` and `8b5abd6`. The reply to ACLED was sent on 30 November 2026. On the same day all ACLED BigQuery tables, the GCS copies and the local data were deleted, and the code was moved here.

## Why it does not run

- It sits outside Bruin's pipeline root (`Bruin/`) and has no `pipeline.yml`, so Bruin does not parse it.
- `ruff` excludes `Archive/` (`pyproject.toml`), and `pytest`'s `testpaths = ["tests"]` keeps it out of the test run.
- Imports in these files point at paths that no longer exist (for example `content_flags`, `services.marts` functions, and the backfill script's old location).
- The BigQuery tables these files read or write no longer exist.

## No ACLED data

This folder contains no ACLED exports, fixtures, derived tables or values. Before the move, comments, docstrings and strings were checked for figures derived from ACLED data (counts, scores, coverage ranges, regime labels for specific weeks). Each one found was replaced with `[withdrawn]`. CLIO's own design parameters (thresholds, window lengths, weights) were kept, because they are not ACLED data.

## Why it is kept

It is kept as a portfolio and engineering record, not for reuse. Do not restore any of it to `Bruin/assets/`, `streamlit/` or `tests/` without the owner's decision. See the standing ACLED rule in `CLAUDE.md`.

## Where the reasoning lives

- ADRs in `docs/02-architecture/adr/` (left in place as history), especially ADR-0002 (regime engine and reporting cutover), ADR-0004 (composite reweighting), ADR-0006 (pressure attribution), ADR-0007 (licensing) and ADR-0016 (rolling correlation retired).
- `docs/02-architecture/decision-log.md`.
- `docs/02-architecture/technical-debt-inventory.md`: TD-04, TD-08, TD-38, TD-40 and TD-136.

## ADR-0006 family note

`mart_pressure_attribution_platform_drivers.sql` and `mart_pressure_attribution_ooni_daily.sql` did not use ACLED data. They read Google Transparency Report and OONI data. They are archived here because they were part of the ADR-0006 pressure-attribution design, which existed to decompose the ACLED-weighted composite index. Without that index the design is retired, and these two marts had no reader left. Their BigQuery tables were not touched by this move.

## Licence

The code is under the repository's MIT licence. ACLED data was used under ACLED's terms, and that use is withdrawn. Nothing in this folder grants or implies any right to ACLED data. See ADR-0007.
