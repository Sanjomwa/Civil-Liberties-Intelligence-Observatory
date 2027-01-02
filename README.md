# CLIO — Civil Liberties Intelligence Observatory

> An open-source Bruin + BigQuery pipeline and a historical Streamlit dashboard of **OONI** internet-measurement results for **Kenya**, focused on information controls (internet censorship, shutdowns, throttling and content takedowns). The data runs from June 2023 to June 2025; nothing is ingested on a schedule. Kenya is the current scope, and the pipeline is built to extend to other countries through configuration. Outputs are confidence-qualified, with "insufficient evidence" allowed as an outcome, and several indicators are experimental.

[![Python](https://img.shields.io/badge/Python-3.12+-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Bruin](https://img.shields.io/badge/Bruin-Orchestration-FF9900?style=for-the-badge)](https://getbruin.com/)
[![BigQuery](https://img.shields.io/badge/BigQuery-Warehouse-4285F4?style=for-the-badge&logo=googlebigquery&logoColor=white)](https://cloud.google.com/bigquery)
[![Streamlit](https://img.shields.io/badge/Streamlit-Intelligence%20Dashboard-FF4B4B?style=for-the-badge&logo=streamlit&logoColor=white)](https://streamlit.io/)
[![Terraform](https://img.shields.io/badge/Terraform-Infrastructure-844FBA?style=for-the-badge&logo=terraform&logoColor=white)](https://www.terraform.io/)
[![DuckDB](https://img.shields.io/badge/DuckDB-Bruin%20Asset%20Runtime-FFF000?style=for-the-badge&logo=duckdb&logoColor=black)](https://duckdb.org/)
[![Parquet](https://img.shields.io/badge/Parquet-Columnar%20Data-005571?style=for-the-badge)](https://parquet.apache.org/)

## Direction (November 2026)

CLIO's focus is information controls: internet censorship, shutdowns, throttling and content takedowns. Network measurement leads: OONI is live today, and outage records from IODA and Cloudflare Radar are held privately for research and don't feed any published figure. Offline context is examined only when a digital signal prompts it, and findings are confidence-qualified, with "insufficient evidence" and "unknown" as allowed outcomes. The dashboard currently shows OONI-based pages only.

## Scope

CLIO (Civil Liberties Intelligence Observatory) shows OONI internet-measurement results for Kenya through governed BigQuery marts and a Streamlit dashboard. The OONI data covers June 2023 – June 2025. Kenya is the current scope, not part of the project's name: country, dataset, and date-range settings are pipeline configuration variables rather than hardcoded assumptions, so the pipeline is built to extend to other countries through configuration. The pipeline is not ingesting new data on a schedule; the dashboard shows a historical backfill, not live monitoring.

The pipeline also holds Google Transparency Report government takedown-request counts as internal context. Their reuse terms could not be determined (see "Data Licensing & Attribution"), so CLIO does not present them as a public data source. The dashboard's Methodology page lists them as internal context. Legal-pressure (Lumen) data is not used: the Lumen figures in the pipeline are synthetic and are excluded from all live output.

The platform is designed to help examine questions such as:

- Did OONI measurement anomalies rise during political stress windows?
- Which protocols' tests looked anomalous against their own baseline?
- On which networks did probes record the most anomalous measurements? (This describes measurements, not what an operator did.)
- Which signals are statistically weak because of sparse data, low confidence, or zero variance?

The platform derives confidence-qualified indicators from historical data; it does not perform live operational surveillance.

## Why This Matters

Digital repression is rarely observable through one clean dataset. It can appear as protocol anomalies, DNS or TCP failures, and inconsistent measurement coverage.

This project treats censorship analysis as an observability and inference problem. It derives auditable statistical outputs from network measurements, while preserving guardrails that prevent weak or sparse evidence from being overstated.

The result is a reference architecture for civil-liberties observability and analytical inference; several of its indicators are experimental or retired, and none has been validated.

---

## History

ACLED data was used in CLIO until November 2026, when its use was withdrawn; CLIO no longer uses ACLED in any form. The retired code is archived, inert, at [`Archive/acled-pipeline/`](Archive/acled-pipeline/README.md). Earlier README text, including the Finance Bill 2024 case study, is in git history. That case study reported a null result for a method that has since been retired ([ADR-0016](docs/02-architecture/adr/0016-episode-based-method-replaces-rolling-correlation.md)); it was not a validation of CLIO's indicators.

---

## Dashboard Showcase

The pages below are the ones in the dashboard's navigation.

### Welcome / What CLIO Is

(screenshot withdrawn, Nov 2026)

What CLIO is and isn't — network-measurement results from OONI probes, with confidence-qualified indicators derived from them.

---

<details>
<summary>Four more dashboard pages</summary>

### Weekly Signal by App

(screenshot withdrawn, Nov 2026)

OONI's weekly anomalous and blocked rates for each app, June 2023 to June 2025. A failed test isn't proof that the app was blocked.

### Protocol Intelligence

![](docs/images/screenshot-protocol-intelligence.png)

Protocol-level regime classification for DNS, HTTP, TCP, and TLS — stress heatmap, per-protocol regime evolution, and a ranking on the latest date in range in one tab; observation-reliability composition and the per-app/per-protocol-layer blocking breakdown (Telegram vs. WhatsApp vs. Signal vs. Psiphon) in the other. Consolidates what were two separate, largely-duplicative pages (TD-16) into one, removing the duplication rather than just relocating it.

### Network Measurement Profiles (ASN)

Per-network (ASN) profiles: blocking signals per 1,000 observations for OONI probes on each network, compared with the same rate for Kenya, with an evidence-reliability score that falls when a network has few days of tests. TCP is left out of the rate. App requests that failed without counting as blocking are shown separately. A network is where a probe measured from. These figures don't show who caused a failure, which can also start upstream, in a transit network or at the service itself. The figures are experimental and haven't been validated.

### Methodology & Statistical Guardrails

(screenshot withdrawn, Nov 2026)

Methodology view documenting how sparse data, confidence weighting, variance checks, and rolling baselines constrain interpretation before signals enter intelligence outputs.

</details>

---

## Hosted Dashboard

Streamlit deployment (the app is hosted; the data it shows is historical — OONI to June 2025):

https://civil-lliberties-intelligence-observatory-toafjdj5xoc.streamlit.app/

The app goes to sleep after a period of inactivity and shows a "wake" button; the first load can take a minute.

A dedicated Welcome page orients first-time visitors — what CLIO is, a one-line guide to every page, a suggested reading order by role (journalist/NGO/legal reader vs. methodology reviewer), and the key caveats stated upfront rather than discovered page-by-page.

Key intelligence surfaces (5 live pages, including Welcome):

- Welcome
- Weekly Signal by App (OONI weekly anomalous and blocked rates, per app test)
- Protocol Intelligence (regime classification, stress heatmap, per-app blocking breakdown)
- Network Measurement Profiles (ASN)
- Methodology & Statistical Guardrails

---

## How Bruin Is Used

- Python ingestion assets
- SQL transformation assets
- Asset dependency orchestration
- Feature and intelligence materialization
- Validation and quality checks
- Historical partition execution
- BigQuery-backed marts
- Streamlit-facing reporting assets

---

## Architecture Overview

```mermaid
flowchart LR
    Sources["OONI (live); Google Transparency (internal context); Lumen (synthetic, benched)"]
    Ingest["Python ingestion and Parquet normalization"]
    Warehouse["BigQuery staging, facts, dimensions, features"]
    Intelligence["protocol regimes, lag relationships"]
    Reporting["Dashboard-facing reporting marts"]
    Contracts["Streamlit query services and dataframe contracts"]
    Dashboard["Streamlit intelligence observatory"]

    Sources --> Ingest
    Ingest --> Warehouse
    Warehouse --> Intelligence
    Intelligence --> Reporting
    Reporting --> Contracts
    Contracts --> Dashboard
```

Design principles:

- Preserve source data as re-runnable analytical inputs.
- Separate ingestion, staging, features, intelligence, and reporting.
- Apply statistical guardrails before surfacing intelligence claims.
- Preserve mart versioning and snapshot metadata in the dashboard.
- Normalize BigQuery date and timestamp types before dashboard validation.
- Treat the system as historical reconstruction, not live surveillance.

**What DuckDB actually does here:** it is not a local analytics/querying layer a developer runs ad hoc — it's the connection Bruin's own CLI uses to execute this pipeline's `type: python` ingestion assets (the `duckdb-parquet` connection declared in `.bruin.yml`/`Bruin/pipeline.yml`), most visibly at the raw→load Parquet boundary (`raw.ooni_conflict_measurements` and similar assets). Each of those assets runs inside its own ephemeral `uv`-managed environment that Bruin builds per `Bruin/requirements.txt` — a separate dependency surface from the top-level `pyproject.toml`/`uv.lock`, which governs local dev tooling (tests, Streamlit, `scripts/`) instead. Confirmed empirically 2026-08-02: `bruin run` against a `duckdb-parquet`-connected asset installs and uses whatever version `Bruin/requirements.txt` pins, independent of what (if anything) is installed in the top-level Python environment.

## Engineering Reliability Controls

| Control                              | Implementation                                                                                                                                                    |
| ------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Contract-enforced schema validation  | `streamlit/core/contracts.py` validates required columns, expected dtypes, and non-null fields for dashboard-facing marts.                                        |
| Environment portability              | `.env.example`, `streamlit/core/config.py`, `TARGET_ENV`, `BRUIN_ENV`, `GOOGLE_CLOUD_PROJECT`, country, date, and dataset settings support runtime configuration. |
| CI-backed verification               | `.github/workflows/lint.yml`, `.github/workflows/tests.yml`, and `tests/test_contracts.py` provide lint and contract-test entry points.                           |
| Query normalization                  | `streamlit/services/bq.py` normalizes BigQuery `DATE` and timestamp outputs before page rendering.                                                                |
| Sparse-window resilience             | Mart fetch contracts allow guarded statistical nulls where sparse history or zero variance makes inference unsafe.                                                |
| Dashboard contract safety            | `streamlit/services/marts.py` centralizes mart queries and validation before page code consumes results.                                                          |
| Service-layer separation of concerns | BigQuery execution, mart access, dataframe validation, reusable components, and page rendering are separated.                                                     |
| Deployment portability               | Dependency pins, `.env.example`, Terraform modules, and Codespaces reinstall commands reduce environment-specific breakage.                                       |

These controls are intended to keep the observatory stable across local development, Codespaces, and cloud-backed BigQuery execution.

## Repository Structure

Generated from the repository's tracked files (`git ls-files`), not the local working tree — some `docs/` subdirectories (internal planning and governance material) are deliberately excluded from the public repository via `.gitignore` and will not appear on a fresh clone.

```text
.
|-- Bruin/
|   |-- README.md
|   |-- pipeline.yml
|   |-- requirements.txt
|   |-- config/
|   |   `-- observatory.yml
|   |-- scripts/
|   |   |-- agreement_check/          # OONI classification agreement-check panel (ADR-0013,
|   |   |                             # workflow_dispatch only -- cron permanently disabled)
|   |   |-- check_coverage/           # Generates the OONI check-coverage page
|   |   |-- content_check/            # Pre-commit tripwire for public docs (TD-132)
|   |   |-- country_literal_check/    # CI guard against hardcoded country literals
|   |   |-- fingerprint/              # Table fingerprint snapshot and compare (TD-178)
|   |   |-- outage_records/           # Loads outage records into a private dataset (ADR-0021)
|   |   |-- private_build/            # Builds newer OONI months in a private dataset before review
|   |   |-- safe_run/                 # Cascade-safe materialize wrapper (ADR-0012): use
|   |   |                             # it for every rebuild after the first full build
|   |   `-- staleness_check/          # Materialization-staleness CI guard
|   `-- assets/
|       |-- ingest/          # Raw source ingestion assets (OONI, Google, Lumen)
|       |-- load/            # GCS and BigQuery external table loaders
|       |-- staging/         # Source normalization models
|       |-- intermediate/    # Cross-source preparation models
|       |-- marts/
|       |   |-- dims/        # Conformed dimensions
|       |   `-- facts/       # Analytics-ready fact tables
|       |-- features/        # Model-ready protocol and pressure features
|       |-- intelligence/    # Regime classification and relationship inference
|       |-- reference/       # Reference seed tables and lookups
|       `-- reporting/       # Dashboard-facing marts
|-- .claude/
|   |-- settings.json
|   `-- skills/clio-verify/         # Checks to run before reporting a change
|-- .devcontainer/
|   |-- devcontainer.json
|   `-- setup-gcp-tooling.sh   # Installs gcloud/bq/bruin tooling on every Codespace rebuild
|-- .env.example                # Portable environment variable template
|-- .github/
|   `-- workflows/
|       |-- lint.yml                    # CI lint scaffolding
|       |-- tests.yml                   # CI test scaffolding
|       |-- gcp-auth.yml                # Workload Identity Federation auth check
|       |-- live-tests.yml              # Manual live-API tests (manual dispatch only)
|       |-- staleness-check.yml         # Materialization-staleness CI job
|       |-- country-literal-check.yml   # Hardcoded-country-literal CI guard
|       `-- ooni-agreement-check.yml    # OONI agreement-check panel (ADR-0013,
|                                       # workflow_dispatch only -- cron permanently disabled)
|-- .vscode/
|   |-- mcp.json
|   `-- settings.json
|-- docs/
|   |-- 02-architecture/     # ADRs, architecture assessment, decision log, TD inventory,
|   |   |                    # data-modelling.md, data_sources.md, erd-lineage.md,
|   |   |                    # methodology.md, methodology-consistency-review.md,
|   |   |                    # implementation-roadmap.md, streamlit-ux-redesign-audit-2026-08-17.md,
|   |   |                    # ooni-check-coverage.md (generated)
|   |   |-- adr/             # Accepted architecture decision records
|   |   `-- ooni-check-coverage/   # check_grid.csv and figure files for the coverage page
|   |-- 03-development/      # README.md, coding standards, testing strategy, documentation
|   |                        # standards, claude-code-environment.md
|   `-- images/              # Dashboard screenshots referenced by this README's
|       |                    # Dashboard Showcase section (moved from repo root)
|       |-- screenshot-asn-behavioral-intelligence.png   # No longer shown in this README
|       |-- screenshot-protocol-intelligence.png
|       `-- (six other screenshots withdrawn, Nov 2026)
|-- Archive/                 # Superseded docs, kept (not deleted) with an explanation
|   |-- README.md            # of what each archived file was and what replaced it
|   `-- acled-pipeline/      # Retired ACLED code (Nov 2026): inert, no ACLED data;
|                            # see its README.md
|-- registrations/
|   `-- shutdowns-and-dissent-v1/
|-- infra/
|   |-- main.tf
|   |-- provider.tf
|   |-- variables.tf
|   |-- terraform.tfvars
|   |-- setup-gcp.sh
|   |-- verify-gcp.sh
|   `-- modules/
|       |-- bigquery/
|       |-- gcs/
|       `-- iam/
|-- llm_report_writer/       # LLM-assisted narrative report drafting + verification
|   |                        # over CLIO's own already-computed marts (ADR-0010) --
|   |                        # never a new-fact source, grounded/completeness-checked
|   |-- report_writer_openai.py
|   |-- template_writer.py
|   |-- claim_check.py
|   |-- causal_language_check.py
|   |-- coherence_check.py
|   |-- completeness_check.py
|   |-- style_lint.py
|   |-- verify_report.py
|   |-- requirements.txt
|   |-- README.md
|   `-- tests/
|-- logs/
|   `-- query_log.sql        # Tracked but empty; TD-32 recommends deletion (not yet done)
|-- scripts/
|   |-- download_ooni.ps1
|   |-- fetch_ooni_receive_times.py  # Adds rows to the receive-time lookup for a new file
|   |-- local_ingest_ooni.py
|   |-- lumen_parquet.py
|   |-- ooni_api_validation.py     # Live cross-check against OONI's own API (rate-limited, disk-cached)
|   `-- ooni_file_list.py          # Reads the list of OONI files (Bruin/config/ooni_files.json)
|-- streamlit/
|   |-- app.py                # Thin st.navigation entrypoint - pages own their
|   |   |                     # title/icon via st.Page(), not filename parsing
|   |-- requirements.txt
|   |-- .streamlit/
|   |   `-- config.toml
|   |-- pages/                # 5 live pages: Welcome, Weekly Signal by App,
|   |   |                     # Protocol Intelligence (consolidated, TD-16),
|   |   |                     # Network Measurement Profiles (ASN), Methodology &
|   |   |                     # Statistical Guardrails
|   |-- services/
|   |   |-- bq.py
|   |   |-- marts.py
|   |   `-- freshness.py
|   |-- core/
|   |   |-- config.py
|   |   |-- constants.py
|   |   |-- contracts.py
|   |   |-- filters.py
|   |   |-- state.py
|   |   `-- theme.py
|   |-- components/
|   |   |-- charts.py
|   |   |-- kpis.py
|   |   |-- labels.py
|   |   |-- status.py
|   |   `-- trust.py          # OONI attribution footer
|   `-- assets/
|       |-- annotations/
|       `-- methodology/
|           `-- thresholds.yml
|-- tests/
|   |-- fixtures/
|   |   |-- LICENSE-NOTE.md
|   |   |-- ooni_dnscheck_bootstrap_classification/
|   |   |-- ooni_signal_probe_version_discard/
|   |   |-- ooni_weekly_golden/
|   |   |-- ooni_whatsapp_endpoints_blocked_count_removed/
|   |   |-- ooni_whatsapp_registration_accessible_classification/
|   |   `-- ooni_whatsapp_web_accessible_classification/
|   |-- test_check_coverage_page.py          # Fails if the generated coverage page is stale
|   |-- test_contracts.py                    # Dashboard contract validation tests
|   |-- test_fingerprint_tables.py
|   |-- test_ooni_asn_tiebreaks.py
|   |-- test_ooni_confirmed_guard.py
|   |-- test_ooni_dns_bogon_classification.py
|   |-- test_ooni_dns_canary_classification.py
|   |-- test_ooni_dnscheck_bootstrap_failed_classification.py
|   |-- test_ooni_signal_probe_version_discard.py
|   |-- test_ooni_tls_failure_evidence_tiering.py
|   |-- test_ooni_tls_handshake_success_fix.py
|   |-- test_ooni_tls_root_ca_exclusion.py
|   |-- test_ooni_weekly_aggregation_golden.py
|   |-- test_ooni_whatsapp_endpoints_blocked_count_removed.py
|   |-- test_ooni_whatsapp_registration_accessible_classification.py
|   |-- test_ooni_whatsapp_web_accessible_classification.py
|   |-- test_ooni_zero_accuracy_rules.py
|   |-- test_outage_records.py               # Loader tests; keeps the private dataset out of public code
|   |-- test_safe_materialize_cost_estimate.py
|   |-- test_safe_materialize_expiry_guard.py
|   `-- test_staleness_check_build_time.py
|-- CLAUDE.md
|-- LICENSE
|-- pyproject.toml
|-- runtime.txt
|-- uv.lock
`-- README.md
```

---

## Quickstart

### 1. Clone

```bash
git clone https://github.com/Sanjomwa/Civil-Liberties-Intelligence-Observatory.git
cd Civil-Liberties-Intelligence-Observatory
```

### 2. Create a Python Environment

Using standard `venv`:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip setuptools wheel
python -m pip install --no-cache-dir -r streamlit/requirements.txt
```

Using `uv`:

```bash
uv venv
source .venv/bin/activate
uv pip install -r streamlit/requirements.txt
```

On Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip setuptools wheel
python -m pip install --no-cache-dir -r streamlit\requirements.txt
```

### 3. Dependency Compatibility

`streamlit/requirements.txt` pins NumPy below 2.0 to avoid ABI conflicts with `pyarrow`/`google-cloud-bigquery`:

```text
numpy>=1.26.4,<2.0
```

(A prior version of this section also described pinned `shapely`/`geopandas` versions for a geospatial stack — corrected here: neither package appears anywhere in `streamlit/requirements.txt`, `pyproject.toml`, `uv.lock`, or the `streamlit/` codebase today. There is no map-rendering dependency in this project currently.)

If dependency state is stale, rebuild the virtual environment and reinstall from `streamlit/requirements.txt`.

### 4. Environment Variables

Replace these values for your own deployment.

```bash
export GOOGLE_CLOUD_PROJECT="encoded-joy-485413-k5"
export GCP_PROJECT_ID="encoded-joy-485413-k5"
export GCS_BUCKET="civil-liberties-data"
export TARGET_ENV="staging"
export BRUIN_ENV="dev"
export COUNTRY="Kenya"
export ISO2="KE"
export DEFAULT_START="2023-06-01"
export DEFAULT_END="2025-06-30"
```

PowerShell:

```powershell
$env:GOOGLE_CLOUD_PROJECT = "encoded-joy-485413-k5"
$env:GCP_PROJECT_ID = "encoded-joy-485413-k5"
$env:GCS_BUCKET = "civil-liberties-data"
$env:TARGET_ENV = "staging"
$env:BRUIN_ENV = "dev"
$env:COUNTRY = "Kenya"
$env:ISO2 = "KE"
$env:DEFAULT_START = "2023-06-01"
$env:DEFAULT_END = "2025-06-30"
```

The Streamlit configuration also supports `.env` values and Bruin configuration defaults.

### 5. Authenticate BigQuery

For local development:

```bash
gcloud auth application-default login
gcloud config set project encoded-joy-485413-k5
```

CI signs in with Workload Identity Federation and uses no key file. The hosted dashboard uses a read-only service-account key, kept in Streamlit's secrets and never in this repository. The one-time setup script `infra/setup-gcp.sh` creates no key file.

### 6. Install Bruin

```bash
curl -LsSf https://getbruin.com/install/cli | sh
bruin --version
```

The Bruin pipeline expects these connection names:

- `bigquery-default`
- `duckdb-parquet`

### 7. Prepare Source Data

Four sources feed the pipeline. Their raw-ingest assets expect real, specific local files — the exact expected filenames and destination paths below are taken directly from each asset's own code (`Bruin/assets/ingest/*.py`), not paraphrased.

| Source | Required? | Where to get it | Exact expected path |
|---|---|---|---|
| **OONI** | Yes — feeds the protocol/censorship-measurement chain, the dashboard's primary evidence source | OONI's public S3 bucket, `s3://ooni-data-eu-fra/raw/<YYYYMMDD>/` (no account needed), fetched with `scripts/download_ooni.ps1` (`aws s3 sync --no-sign-request`, Kenya only; give the folder and the dates as parameters, then move the files to the path at right). CLIO's corpus contains six test types: dnscheck, WhatsApp, Telegram, Psiphon, Signal and Tor. Web Connectivity and Facebook Messenger were missing because the script's patterns used `web_connectivity`/`facebook_messenger`, while the bucket's folders are `webconnectivity`/`facebookmessenger`; the script now uses the folder names, with Web Connectivity off by default because of its size (about 90 GB compressed for this window) and Facebook Messenger off because CLIO's rules for it have never been checked on real records. **Web Connectivity and Facebook Messenger are not in the corpus**, although OONI holds about 5.1 million and 51,000 Kenya measurements of them for 2023-06-01 to 2025-06-30 (OONI aggregation API, checked 2026-11-05). CLIO's OONI layer therefore does not cover website blocking. | `.jsonl.gz` files under `data/dev/ooni/ooni-kenya-censorship/`, normalized by `raw.ooni_conflict_measurements` into `data/dev/ooni/ooni_measurements.parquet` |
| **Google Transparency Report** | Feeds `platform_pressure_score` (internal context; reuse terms undetermined); the pipeline can be scoped to skip it (see below) | Google's Transparency Report government-requests pages, CSV export per report type (no official bulk API confirmed — see `docs/02-architecture/data_sources.md`) | `data/dev/google/google-government-removal-requests.csv` and `data/dev/google/google-government-detailed-removal-requests.csv` |
| **Lumen** | No — nothing to obtain | N/A. `raw.lumen_requests` fabricates its rows in code (`np.random.seed(42)`, deterministic); it does not read any external file. This branch is also formally excluded from the composite pressure score (ADR-0004) — it materializes but nothing live reads it. | N/A |

**A real, disclosed reproducibility limitation:** the raw source files under `data/dev/` are not in this repository; you have to obtain them yourself. The ingest and load scripts find them relative to the repository root (`Path(__file__).resolve().parents[3]`), so a clone at any location works once the files are in place. The OONI reader writes a manifest beside its Parquet file (hash, row count, records left out by reason, bad files), and the load step refuses a file that doesn't match it. **If you haven't downloaded the OONI files with `scripts/download_ooni.ps1`, you cannot reproduce the full pipeline end-to-end** — this is a genuine boundary, not a "just clone and run" claim. A partial run scoped to whichever source(s) you do have real data for is possible via Bruin's `--selector`/`--exclude-tag`/`--tag` flags (`bruin run --help`), since Bruin's DAG only materializes an asset once its declared dependencies exist — running the full `pipeline.yml` default against incomplete source data will halt at the first missing upstream asset, not degrade gracefully.

See `docs/02-architecture/data_sources.md` for full per-source licensing, grain, and known-limitation detail, and `docs/02-architecture/data-modelling.md` for schema/modeling detail.

### 8. Run Bruin

For a first full build in your own project, from the repository root:

```bash
cd Bruin
bruin run pipeline.yml
```

Bruin leaves a 24-hour expiry on seed and Python tables, so after a bare run those tables are deleted a day later unless you clear it.

To rebuild an asset in an existing deployment, use the wrapper instead, from the repository root. It rebuilds everything downstream, checks for stale tables and clears that expiry. Look at the plan and its cost first:

```bash
python Bruin/scripts/safe_run/safe_materialize.py --dry-run Bruin/assets/features/protocol_daily_signals.sql
python Bruin/scripts/safe_run/safe_materialize.py Bruin/assets/features/protocol_daily_signals.sql
```

### 9. Launch Streamlit

From the repository root:

```bash
cd streamlit
python -m streamlit run app.py
```

Open:

```text
http://localhost:8501
```

### 10. Codespaces Clean Reinstall

```bash
cd /workspaces/Civil-Liberties-and-Censorship-Analysis-with-Bruin
deactivate 2>/dev/null || true
rm -rf .venv
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip setuptools wheel
python -m pip install --no-cache-dir -r streamlit/requirements.txt

python - <<'PY'
import numpy
from google.cloud import bigquery
print("numpy", numpy.__version__)
print("bigquery import ok")
PY

cd streamlit
python -m streamlit run app.py
```

Expected NumPy version:

```text
1.26.x
```

---

## Data Model and Methodology

The pipeline's live evidence source is OONI; it also holds Google Transparency Report takedown-request counts as internal context (reuse terms undetermined) and a currently-synthetic, benched Lumen branch. Sources run through seven layers (raw → staging → intermediate → features → intelligence → marts → reporting). Full detail lives in three dedicated documents rather than duplicated here, so this section doesn't become a second, silently-drifting copy of them:

The repository also holds a prototype AI-assisted report writer, `llm_report_writer/` (ADR-0010). It is designed to draft narrative report text only from CLIO's own already-computed marts — never a new fact sourced from outside CLIO — with every generated claim re-checked against the exact mart row it cites, plus a completeness check that a report citing synthetic-derived data (e.g. Lumen) must include the required disclosure. It has been run live only in a one-off evaluation (2026-08-03: drafts for 11 historical windows compared with a template baseline, plus one follow-up spot-check; see `decision-log.md`), producing internal drafts, not published reports. It is not part of the dashboard, sits outside Bruin's DAG, and is not run by the pipeline or on a schedule.

- **[`docs/02-architecture/data_sources.md`](docs/02-architecture/data_sources.md)** — every source's real grain, licensing status, and ingestion path, plus which additional sources are recommended but not yet ingested (STOP/Access Now, CPJ, Freedom House) or held privately (IODA, Cloudflare Radar).
- **[`docs/02-architecture/data-modelling.md`](docs/02-architecture/data-modelling.md)** — the live dimension/fact/reporting schema, with a Mermaid ER diagram generated from the actual BigQuery schema, and a documented gotcha (two different `composite_pressure_score` formulas share a column name across two tables — see that doc before assuming which one you're reading).
- **[`docs/02-architecture/erd-lineage.md`](docs/02-architecture/erd-lineage.md)** — the full pipeline dependency graph per source, generated from the live Bruin DAG, including the materialization-staleness CI check that keeps it from silently going stale.

### Statistical Methodology

The pressure-correlation material below describes a method retired in November 2026 ([ADR-0016](docs/02-architecture/adr/0016-episode-based-method-replaces-rolling-correlation.md)); it is kept for reference and no longer used for findings.

The platform uses guarded statistical inference rather than raw-count interpretation.

Core methods:

- Rolling baselines compare current pressure against recent historical behavior.
- Anomaly scoring measures protocol deviation from expected signal patterns.
- Sparse-window suppression prevents weak evidence from producing strong claims.
- Confidence weighting gives stronger influence to higher-quality observations.
- Variance guardrails suppress correlation claims when statistical windows collapse.
- Protocol inference evaluates DNS, HTTP, TCP, and TLS regime behavior.
- Retired: Pressure correlation modeling aligns protocol anomalies with national pressure signals.

> **Retired pending removal (2026-11-14, ADR-0016).** The rolling OONI–pressure correlation is no longer used for findings. It is being replaced by an episode-based method; see [ADR-0016](docs/02-architecture/adr/0016-episode-based-method-replaces-rolling-correlation.md).

Correlation outputs include:

- `SYNCHRONIZED_ESCALATION`
- `INVERSE_MOVEMENT`
- `PROTOCOL_DIVERGENCE`
- `PRESSURE_ONLY`
- `NO_CLEAR_ALIGNMENT`

These states are analytical indicators, not causal findings.

## Validation and Contracts

The repository includes Bruin validation assets, Streamlit dataframe contracts, and pytest-based contract checks.

- **Data-quality check coverage:** which checks exist for each OONI table, by dimension (check coverage, not a quality grade): [docs/02-architecture/ooni-check-coverage.md](docs/02-architecture/ooni-check-coverage.md)

Bruin validation assets:

- `features.validate_protocol_daily_signals`
- `intelligence.validate_ooni_intelligence_contracts`

Streamlit contract layer:

- validates required mart columns
- coerces date and timestamp fields
- coerces numeric display fields
- supports string ASNs
- permits valid sparse-window nulls
- returns empty dataframes only for true contract failures

Automated test entry point:

```bash
pytest -q
```

Lint entry point:

```bash
ruff check .
```

### Validation History

Run commands and asset names tell you validation *exists*; they don't tell you what's actually been checked or what came back. This section states that plainly, with real numbers, not vague claims — full detail lives in `docs/02-architecture/technical-debt-inventory.md` and `docs/02-architecture/decision-log.md`; this is the top-line summary, not a duplicate of either.

**Current test suite.** The repository's test suite (`pytest -q`, re-run 2026-11-30 without BigQuery access) reports 49 passed, 43 skipped. The skips are the BigQuery-gated tests, not failures — but they are most of the behavioural tests. The tests that run the classification and aggregation logic against data need BigQuery, and they are skipped in CI, where `tests.yml` has no GCP credentials (TD-39). The tests that pass offline are mostly static checks of the SQL text and its lookup tables, plus the Streamlit contract helper.

**A disclosed, self-found bug: 91.5% of the TLS observation table was misclassified for months.** `stg.ooni_tls_observations.handshake_success` was structurally `NULL` for 100% of 422,487 rows across every ingested app (Signal, WhatsApp, Telegram, Psiphon) — the extraction read a JSONPath (`$.status.success`) that belongs to a different OONI data shape than TLS handshake objects actually have. The consequence: 386,617 of 422,487 rows (91.5%) that should have read `OK` (a genuinely successful handshake) instead fell through to `UNKNOWN`. Found and fixed on this project's own initiative — not flagged by an outside party — and disclosed here rather than left to be found later in the commit history. Full before/after numbers per app, and the downstream cascade this fix was traced through, are in `technical-debt-inventory.md`'s TD-72 entry.

**External validation against OONI's own live API (2026-08-01), not just this project's own tables.** A dedicated validation pass checked CLIO's TLS classification against OONI's raw measurement JSON directly, across four independent strata (~1,054 live API calls against `api.ooni.org`, rate-limited, disk-cached):

- **Core premise: 100/100 exact matches.** Sampled rows CLIO moved `UNKNOWN`→`OK` were checked against OONI's raw JSON at the exact recorded offset — did `failure` actually show present-and-null, or was an extraction miss silently read as a false success? Zero divergences.
- **Extractor verbatim match: 113/113.** Every available row for CLIO's four re-tiered TLS failure modes matched OONI's raw `failure` string exactly.
- **All 361 real `BLOCKED` rows individually checked, not sampled.** In August 2026 all 361 TLS observations CLIO then classified BLOCKED were checked against OONI's own records: 281 agreed, and 80 came from measurements OONI itself scores at zero accuracy. A November 2026 check found that those measurements had been explained but never excluded from CLIO's counts, and that CLIO's copy of OONI's discard rules was out of date (ADR-0017). CLIO now applies OONI's current rules at both measurement and observation level: 90 of the 361 TLS observations are excluded, and 271 remain classified BLOCKED. This checks the precision of CLIO's BLOCKED rows only; it does not measure recall (blocking CLIO failed to mark BLOCKED).
- **Residual sample (informational): 99/100.** A sample of the remaining ambiguous `ssl_*` `UNKNOWN` rows would be discarded by the same known-bad-probe-version table — a concrete, evidence-backed lead for a still-open confidence-elevation question, not itself a pass/fail check.

Full stratum-by-stratum methodology is in `decision-log.md`'s 2026-08-01 (fifth session) entry.

This project also has an on-demand guardrail that re-checks a sample of its OONI-based classifications against OONI's own published measurement data, to catch drift or regressions in how CLIO interprets raw network measurements. It is run by hand (`workflow_dispatch` on `ooni-agreement-check.yml`, or the script locally), typically after the OONI verdict chain is rematerialized; its weekly cron is permanently disabled. See `docs/02-architecture/adr/0013-ooni-agreement-check-external-reference-oracle-guardrail.md` for the full design, including how the check panel is chosen and why it's kept public.

## Infrastructure and Deployment

Terraform under `infra/` provisions the cloud backbone:

- Google Cloud Storage bucket
- BigQuery staging and production datasets
- IAM bindings

Deployment portability is supported through:

- environment variable configuration
- `.env.example`
- Terraform modules
- pinned dashboard dependencies
- CI lint and test workflows

Additional production controls may include: secret management, least-privilege IAM, remote Terraform state, authenticated dashboard hosting, and BigQuery cost controls.

## Roadmap

Near-term platform evolution:

- Multi-country expansion using configurable country, dataset, and date settings
- Deeper mart contract coverage across all dashboard-facing models
- Evidence lineage tracing from dashboard scores back to source records
- Deployment hardening for authenticated cloud hosting
- Reporting API layer over curated marts

## Responsible Use

This system is observational and historical. It does not identify individuals, track users, exploit networks, or provide real-time operational surveillance.

- **No individual attribution.** Only aggregated, publicly available datasets are used; there is no ingestion of personally identifiable information and no attempt to de-anonymize or infer identities. All analysis operates at country, network, or platform level — never at the level of a specific person, activist, or journalist.
- **No political stance embedded.** The models measure signals, not blame. Outputs are evidence-weighted indicators, not definitive proof of intent or causality, and should not be read as an accusation or endorsement.
- **No exploitation tooling.** Nothing in this repository is designed to exploit vulnerabilities, target infrastructure, or enable censorship. The system is observational, not operational.
- **Responsible interpretation is expected of anyone using this project's outputs** — avoid misrepresenting findings, avoid unsupported conclusions, and never use outputs to justify harm, discrimination, or misinformation.

Civil-liberties analysis requires context, source awareness, and careful communication: observed correlations (e.g. an anomaly alongside a political event) do not imply direct causation, and results should be interpreted alongside political context, legal frameworks, and known infrastructure limitations.

## Data Licensing & Attribution

CLIO's evidence sources carry their own, separate licensing terms, re-verified directly from primary sources:

- **OONI** — CC BY-NC-SA 4.0 (Attribution-NonCommercial-ShareAlike).
Findings and datasets that adapt OONI data are released under CC BY-NC-SA 4.0, as OONI's licence requires; the maintainer has asked OONI for its interpretation of how this applies to derived findings.
- **Google Transparency Report** — no source-specific reuse license could be located despite direct search; status is **Cannot Determine**, not assumed compliant.
- **Lumen Database** — the platform's current Lumen-derived figures are synthetic placeholders, not real Lumen data, and are excluded from all live output (see "Data Model and Methodology" above).

Because of the OONI terms above, **CLIO's OONI-derived intelligence layer is treated as non-commercial and grant/public-interest-funded for the foreseeable term, not as a product for direct sale.** This project does not redistribute the underlying third-party datasets — only transforms them into attributed, confidence-qualified findings — but transformation does not, on its own, remove OONI's NonCommercial restriction.
This posture governs CLIO's data and findings; it is separate from the MIT license on this repository's own code (see below).

Some test fixtures contain OONI data (CC BY-NC-SA 4.0), not MIT-licensed code; see [`tests/fixtures/LICENSE-NOTE.md`](tests/fixtures/LICENSE-NOTE.md).

**Before relying on any CLIO finding commercially** — including in a paid engagement, product, or service — contact the maintainer first (see below). CLIO's current default is non-commercial; nothing in this repository should be read as a license to resell OONI-derived findings.

## How to Cite CLIO

If citing CLIO's findings in research, journalism, or advocacy work:

> CLIO (Civil Liberties Intelligence Observatory), Samwel Njogu, [github.com/Sanjomwa/Civil-Liberties-Intelligence-Observatory](https://github.com/Sanjomwa/Civil-Liberties-Intelligence-Observatory). Accessed [date]. Findings derived from OONI (CC BY-NC-SA 4.0) — see "Data Licensing & Attribution" above for OONI's own required citation elements.

Findings that draw on OONI data should also carry OONI's own required attribution (credit, license link, and any changes made) — not CLIO's citation alone. See "Data Licensing & Attribution" above.

## Attribution and License

Maintained by Samwel Njogu  
LinkedIn: [www.linkedin.com/in/samwel-mwaniki-6482563b2](https://www.linkedin.com/in/samwel-mwaniki-6482563b2)

Built as a civil-liberties observability platform — currently piloted in Kenya — using Bruin, BigQuery, Streamlit, Terraform, Python, and OONI data. A Lumen-derived legal-pressure signal exists in the pipeline but is currently synthetic and benched from all live output (see "Data Licensing & Attribution" above).

This repository's own code is licensed under the MIT License. Third-party data sources retain their own separate licensing terms — see "Data Licensing & Attribution" above.
