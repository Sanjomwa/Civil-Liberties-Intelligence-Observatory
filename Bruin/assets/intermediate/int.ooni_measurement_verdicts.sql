/* @bruin
name: int.ooni_measurement_verdicts
type: bq.sql
connection: bigquery-default

tags:
  - int_bq
  - dataset_ooni
  - ooni_verdict_phase_2

description: |
  TD-91 (2026-08-16): the published table. A trivial passthrough of
  int.ooni_measurement_verdicts_candidate -- all real computation, every
  column, and full documentation live there now. This file's own
  `depends:` on the confirmed_guard is the actual write-order guarantee:
  Bruin's DAG will not run this SELECT until
  int.ooni_measurement_verdicts_confirmed_guard has already run and
  passed against the candidate, so a CONFIRMED-outside-web_connectivity
  violation blocks this table from ever refreshing -- the previously-
  published (good) data stays live and queryable instead of being
  silently replaced by a violating one.

  Any future consumer of OONI verdict data should query THIS table, not
  the candidate -- the candidate is allowed to (briefly, only ever within
  a single failed/guard-blocked run) contain unvalidated data; this one
  is not.

depends:
  - int.ooni_measurement_verdicts_candidate
  - int.ooni_measurement_verdicts_confirmed_guard

materialization:
  type: table
  strategy: create+replace

custom_checks:
  - name: rows_match_source_by_test_and_month
    description: TD-194. Counts the groups of test and month that are only here or only in int.ooni_measurement_verdicts_candidate, or whose row counts differ; 1 when both are empty. Must stay 0.
    query: |
      WITH here AS (
        SELECT
          IFNULL(test_name, 'none') AS test_name,
          IFNULL(FORMAT_DATE('%Y-%m', measurement_date), 'none') AS month,
          COUNT(*) AS n
        FROM `{{ var.project_id }}.int.ooni_measurement_verdicts`
        GROUP BY 1, 2
      ),
      source AS (
        SELECT
          IFNULL(test_name, 'none') AS test_name,
          IFNULL(FORMAT_DATE('%Y-%m', measurement_date), 'none') AS month,
          COUNT(*) AS n
        FROM `{{ var.project_id }}.int.ooni_measurement_verdicts_candidate`
        GROUP BY 1, 2
      )
      SELECT COUNTIF(here.n IS DISTINCT FROM source.n) + IF(COUNT(*) = 0, 1, 0)
      FROM here
      FULL OUTER JOIN source USING (test_name, month)
    value: 0
  - name: only_the_configured_country
    description: TD-194. Counts rows of any other country than the one the run is for, or 1 when the table is empty. Must stay 0.
    query: |
      SELECT COUNTIF(country IS DISTINCT FROM '{{ var.iso2 }}') + IF(COUNT(*) = 0, 1, 0)
      FROM `{{ var.project_id }}.int.ooni_measurement_verdicts`
    value: 0

columns:
  - name: measurement_id
    type: string
    description: OONI measurement identifier. Grain is one row per measurement.
    checks:
      - name: not_null
      - name: unique
  - name: test_name
    type: string
    description: OONI test that produced the measurement, for example web_connectivity, signal, whatsapp, telegram, psiphon or dnscheck.
  - name: probe_asn
    type: integer
    description: Autonomous system number of the network the probe ran on.
  - name: probe_network_name
    type: string
    description: Name of the probe's network as reported in the measurement.
  - name: country
    type: string
    description: Two-letter ISO 3166-1 country code of the probe.
  - name: measurement_date
    type: date
    description: UTC calendar date of measurement_start_time.
  - name: measurement_start_time
    type: timestamp
    description: UTC time the probe started the measurement.
  - name: measurement_failure
    type: string
    description: Top-level failure key of the raw measurement envelope. OONI defines no such field, so it is NULL on every row; any non-NULL value would make ooni_verdict FAILED.
  - name: psiphon_failure
    type: string
    description: Failure string from the Psiphon test's test_keys.failure; NULL for other tests and for successful runs. A non-NULL value makes ooni_verdict FAILED.
  - name: signal_legacy_endpoint_nxdomain_only
    type: boolean
    description: For signal measurements, TRUE when the only failures were NXDOMAIN answers for two hostnames outside OONI's current Signal test specification. Such measurements get ooni_verdict FAILED. NULL or FALSE otherwise.
  - name: dnscheck_bootstrap_failure
    type: string
    description: Failure string from the dnscheck test's test_keys.bootstrap_failure; NULL for other tests and for successful runs. dns_bogon_error leaves the verdict to test_anomaly_flag (ANOMALOUS); any other non-NULL value makes ooni_verdict FAILED.
  - name: fingerprint_match_id
    type: string
    description: Identifier of a matched blocking fingerprint. Populated only for web_connectivity, and always NULL until fingerprint matching is implemented. A non-NULL value would make ooni_verdict CONFIRMED.
  - name: control_failure
    type: string
    description: Control-side failure from web_connectivity's test_keys.control_failure; NULL for other tests. A non-NULL value makes ooni_verdict FAILED.
  - name: web_blocking_type
    type: string
    description: For web_connectivity, the probe's own blocking classification (for example dns, tcp_ip, http-failure, http-diff) when it is neither NULL nor 'false'; NULL otherwise.
  - name: test_anomaly_flag
    type: boolean
    description: Per-test anomaly flag derived from the probe's own summary fields. TRUE means the test reports interference, FALSE means it does not, and NULL means it could not be determined (and for tests without an implemented rule). Feeds ooni_verdict.
  - name: ooni_verdict_source
    type: string
    description: How the verdict is derived for this test_name. PROBE_SUMMARY_FIELD for tests scored from the probe's summary fields, PARTIAL_BOOTSTRAP_ONLY for dnscheck (bootstrap failure only), NOT_IMPLEMENTED for tests with no rule (for example tor).
  - name: ooni_zero_accuracy_rule_id
    type: string
    description: Identifier of the first adopted OONI zero-accuracy rule the measurement meets, from int.ooni_zero_accuracy_measurements; NULL when it meets none. When set, probe_accuracy_gate is DISCARDED_OONI_ZERO_ACCURACY.
  - name: probe_accuracy_gate
    type: string
    description: Whether the measurement is scored. SCORED, DISCARDED_OONI_ZERO_ACCURACY (OONI's scorer gives it zero accuracy), DISCARDED_BAD_PROBE_VERSION (a known-defective probe version), or UNKNOWN_VERSION (no entry for this test and version). Discarded rows have a NULL ooni_verdict.
  - name: ooni_verdict
    type: string
    description: Verdict in OONI's vocabulary. CONFIRMED (fingerprint match, web_connectivity only), FAILED (a failure field is set), ANOMALOUS (test_anomaly_flag is TRUE), OK (flag is FALSE). NULL when the measurement is discarded by probe_accuracy_gate, the test is not implemented, or the flag could not be determined.
    checks:
      - name: accepted_values
        value: [OK, CONFIRMED, ANOMALOUS, FAILED]
  - name: int_extracted_at
    type: timestamp
    description: Time this table was built (UTC).
@bruin */

SELECT *
FROM `{{ var.project_id }}.int.ooni_measurement_verdicts_candidate`;
