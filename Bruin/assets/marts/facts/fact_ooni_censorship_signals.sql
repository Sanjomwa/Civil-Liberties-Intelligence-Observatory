/* @bruin
name: marts.fact_ooni_censorship_signals
type: bq.sql
connection: bigquery-default

tags:
  - marts_bq
  - dataset_ooni

description: |
  OONI censorship signal fact.
  Grain: one protocol-level experiment result.

  ADR-0017 (2026-11-22): rows whose measurement OONI's current scoring code
  gives zero accuracy (int.ooni_experiment_results.ooni_zero_accuracy_rule_id
  IS NOT NULL) are left out here. This is the one shared filter point for
  every asset that counts observations through this table
  (features.protocol_daily_signals and marts.fact_protocol_blocking_summary),
  so their numerators and
  denominators both drop those rows. The rows stay in
  int.ooni_experiment_results, flagged. features.ooni_weekly_signals reads
  int.ooni_experiment_results directly and applies the same filter itself.

depends:
  - int.ooni_experiment_results

materialization:
  type: table
  strategy: create+replace

custom_checks:
  - name: rows_match_scored_results_by_test_and_month
    description: TD-194. Counts the groups of test and month that are only here or only in int.ooni_experiment_results without its zero-accuracy rows, or whose row counts differ; 1 when both are empty. Must stay 0.
    query: |
      WITH here AS (
        SELECT
          IFNULL(test_name, 'none') AS test_name,
          IFNULL(FORMAT_DATE('%Y-%m', measurement_date), 'none') AS month,
          COUNT(*) AS n
        FROM `{{ var.project_id }}.marts.fact_ooni_censorship_signals`
        GROUP BY 1, 2
      ),
      source AS (
        SELECT
          IFNULL(test_name, 'none') AS test_name,
          IFNULL(FORMAT_DATE('%Y-%m', measurement_date), 'none') AS month,
          COUNT(*) AS n
        FROM `{{ var.project_id }}.int.ooni_experiment_results`
        WHERE ooni_zero_accuracy_rule_id IS NULL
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
      FROM `{{ var.project_id }}.marts.fact_ooni_censorship_signals`
    value: 0

columns:
  - name: experiment_result_id
    type: string
    description: MD5 hash (hex) of observation_id, result_state and blocking_detail from int.ooni_experiment_results. Unique per row; the table's grain is one interpreted result per protocol observation.
    checks:
      - name: not_null
      - name: unique
  - name: observation_id
    type: string
    description: Identifier of the protocol observation (one DNS answer or lookup, TCP connection, TLS handshake or HTTP request).
  - name: measurement_id
    type: string
    description: OONI measurement the observation belongs to. Many observations share one measurement_id.
  - name: country
    type: string
    description: Two-letter ISO 3166-1 country code of the probe.
  - name: probe_asn
    type: integer
    description: Autonomous system number of the network the probe ran on.
  - name: probe_network_name
    type: string
    description: Name of the probe's network as reported in the measurement.
  - name: test_name
    type: string
    description: OONI test that produced the measurement, for example signal, whatsapp, telegram or dnscheck.
  - name: test_version
    type: string
    description: Version of the OONI test that produced the measurement.
  - name: target
    type: string
    description: Input of the measurement (the URL or hostname the test was given); NULL when the test has no input.
  - name: protocol
    type: string
    description: Protocol layer of the observation. One of dns, tcp, tls, http.
  - name: observation_target
    type: string
    description: What the observation was about. dns - the queried hostname; tcp - the IP address; tls - the server name, or the IP address when there is none; http - the request URL, or the measurement target when there is none.
  - name: endpoint_ip
    type: string
    description: IP address involved. dns - the answer value; tcp and tls - the connected address; NULL for http.
  - name: endpoint_port
    type: integer
    description: Port of the connection for tcp and tls observations; NULL for dns and http.
  - name: measurement_start_time
    type: timestamp
    description: UTC time the probe started the measurement.
  - name: measurement_date
    type: date
    description: UTC calendar date of measurement_start_time.
  - name: result_state
    type: string
    description: Interpretation of the single observation. BLOCKED (interference evidence), OK (including any HTTP response with a status code and no transport failure, other than 451), DOWN (a DNS NXDOMAIN, or a TCP or TLS timeout; DNS and HTTP timeouts are UNKNOWN) or UNKNOWN.
  - name: is_blocking_signal
    type: boolean
    description: TRUE when result_state is BLOCKED. Rows whose measurement OONI's scorer gives zero accuracy are not in this table, so it is never TRUE for them.
  - name: blocking_detail
    type: string
    description: Protocol-prefixed label for the reason behind result_state, for example dns.bogon, tcp.rst, tls.timeout or http.451.
  - name: failure_reason
    type: string
    description: Raw failure string the probe reported for the observation; NULL when the observation reported no failure.
  - name: confidence_score
    type: float
    description: Fixed heuristic confidence in result_state, between 0 and 1. Not a probability.
  - name: int_extracted_at
    type: timestamp
    description: Time int.ooni_experiment_results was built (UTC), carried through unchanged.
@bruin */

SELECT
  experiment_result_id,
  observation_id,
  measurement_id,
  country,
  probe_asn,
  probe_network_name,
  test_name,
  test_version,
  target,
  protocol,
  observation_target,
  endpoint_ip,
  endpoint_port,
  measurement_start_time,
  measurement_date,
  result_state,
  is_blocking_signal,
  blocking_detail,
  failure_reason,
  confidence_score,
  int_extracted_at
FROM `{{ var.project_id }}.int.ooni_experiment_results`
WHERE ooni_zero_accuracy_rule_id IS NULL;

