# Trace a dashboard number to its OONI records

Use this when someone says a figure looks wrong, or before you quote one. The example is a network's rate on Network Measurement Profiles. Other pages start from different tables. On Weekly Signal by App, the blocked rate comes from `int.ooni_experiment_results` (step 5) and the anomalous rate from `int.ooni_measurement_verdicts`, which holds one verdict for each test.

You need read access to the project's BigQuery tables. Price each query with a dry run, and don't read the raw JSON columns of `stg.ooni_measurements`: they cost about 30 GiB a time.

| Step | Where | What to do |
|---|---|---|
| 1. The figure | The page | Note the page, the network, the figure and the snapshot date |
| 2. The query | `streamlit/services/marts.py`, `get_asn_behavior()` | It reads `reporting.asn_behavior_profile_mart` |
| 3. The formula | `Bruin/assets/reporting/asn_behavior_profile_mart.sql`, CTEs `asn_rate_evidence` and `country_rate` | 1,000 × blocking signals ÷ observations, TCP left out. Recompute it from `features.protocol_daily_signals` for that network. The page shows both numbers below the rate. The mart has them as `observations_non_tcp` and `blocking_signals_non_tcp`, and splits the signals into `blocking_signals_dnscheck` and `blocking_signals_app_tests` |
| 4. The rows | `marts.fact_ooni_censorship_signals` | Take the rows for the same network, dates and protocols |
| 5. The classification | `int.ooni_experiment_results` | See how each row was judged: `result_state`, `blocking_detail`, `is_blocking_signal`, `exclusion_reason` |
| 6. The test | `stg.ooni_measurements`, joined on `measurement_id` | Get `report_id`, which the tables above don't have. They hold `input` under the name `target` |
| 7. OONI's own record | [OONI Explorer](https://explorer.ooni.org) or OONI's API, by `report_id` and, where the test has one, `input` | Compare what OONI recorded with step 5 |

## Where the trail stops

- **`measurement_id` is CLIO's own.** Where OONI's file carries no identifier, CLIO makes one from a hash of the source file, the report ID and the record. `Bruin/assets/staging/stg.ooni.sql` made today's IDs; `stable_measurement_id` in `scripts/local_ingest_ooni.py` uses the same formula. OONI doesn't know it. Use `report_id`.
- **The raw files aren't in this repository.** They come from OONI's public bucket; `scripts/download_ooni.ps1` shows the folder layout.
- **The pages have no link from a figure to its tests.** The README lists lineage tracing as future work.
- **A match with OONI shows that the record was carried through correctly.** It doesn't show that the classification is right, or who caused a failure.
