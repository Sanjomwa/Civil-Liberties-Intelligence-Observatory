/* @bruin
tags:
  - marts_bq
  - dataset_ooni

name: marts.fact_protocol_blocking_summary
type: bq.sql
connection: bigquery-default

description: |
  Monthly aggregation of OONI protocol-level experiment results.
  Aligned to OONI v5 observation/result philosophy.

owner: civil-liberties-pipeline

depends:
  - marts.fact_ooni_censorship_signals
  - marts.dim_censorship_confidence

materialization:
  type: table
  strategy: create+replace

columns:
  - name: month_date
    type: date
    description: First day of the measurement month. Part of the grain (month_date, country, test_name, protocol); year, month and year_month are derived from it.
    checks:
      - name: not_null
  - name: country
    type: string
    description: Probe country code as carried from marts.fact_ooni_censorship_signals. Part of the grain.
    checks:
      - name: not_null
  - name: test_name
    type: string
    description: OONI test name. Part of the grain.
    checks:
      - name: not_null
  - name: protocol
    type: string
    description: Protocol layer of the experiment result. Part of the grain.
    checks:
      - name: not_null
  - name: high_confidence_events
    type: integer
    description: Blocking signals (is_blocking_signal) whose confidence_score falls in the HIGH tier of marts.dim_censorship_confidence. Counted over blocking signals only since 2026-12-16 (TD-186); before that it counted every observation.
  - name: medium_confidence_events
    type: integer
    description: Blocking signals (is_blocking_signal) whose confidence_score falls in the MEDIUM tier of marts.dim_censorship_confidence. Counted over blocking signals only since 2026-12-16 (TD-186); before that it counted every observation, so successful observations at 0.70 were included.
  - name: low_confidence_events
    type: integer
    description: Blocking signals (is_blocking_signal) whose confidence_score falls in the LOW tier of marts.dim_censorship_confidence, or has no tier. Counted over blocking signals only since 2026-12-16 (TD-186); before that it counted every observation.

custom_checks:
  - name: one_row_per_month_country_test_protocol
    description: TD-171. The GROUP BY grain (month_date, country, test_name, protocol) is unique. Must stay 0.
    query: |
      SELECT COUNT(*) - COUNT(DISTINCT TO_JSON_STRING(STRUCT(month_date, country, test_name, protocol)))
      FROM `{{ var.project_id }}.marts.fact_protocol_blocking_summary`
    value: 0
  - name: totals_match_fact_by_month_test_and_protocol
    description: TD-194. Counts the groups of month, test and protocol that are only here or only in marts.fact_ooni_censorship_signals, or where total_experiment_results doesn't add up to that table's rows; 1 when both are empty. Must stay 0.
    query: |
      WITH here AS (
        SELECT
          IFNULL(FORMAT_DATE('%Y-%m', month_date), 'none') AS month,
          IFNULL(test_name, 'none') AS test_name,
          IFNULL(protocol, 'none') AS protocol,
          SUM(total_experiment_results) AS n
        FROM `{{ var.project_id }}.marts.fact_protocol_blocking_summary`
        GROUP BY 1, 2, 3
      ),
      source AS (
        SELECT
          IFNULL(FORMAT_DATE('%Y-%m', measurement_date), 'none') AS month,
          IFNULL(test_name, 'none') AS test_name,
          IFNULL(protocol, 'none') AS protocol,
          COUNT(*) AS n
        FROM `{{ var.project_id }}.marts.fact_ooni_censorship_signals`
        GROUP BY 1, 2, 3
      )
      SELECT COUNTIF(here.n IS NULL OR here.n IS DISTINCT FROM source.n) + IF(COUNT(*) = 0, 1, 0)
      FROM here
      FULL OUTER JOIN source USING (month, test_name, protocol)
    value: 0
  - name: only_the_configured_country
    description: TD-194. Counts rows of any other country than the one the run is for, or 1 when the table is empty. Must stay 0.
    query: |
      SELECT COUNTIF(country IS DISTINCT FROM '{{ var.iso2 }}') + IF(COUNT(*) = 0, 1, 0)
      FROM `{{ var.project_id }}.marts.fact_protocol_blocking_summary`
    value: 0
@bruin */

WITH base AS (

    SELECT
        measurement_date,
        DATE_TRUNC(measurement_date, MONTH) AS month_date,

        EXTRACT(YEAR FROM measurement_date) AS year,
        EXTRACT(MONTH FROM measurement_date) AS month,
        FORMAT_DATE('%Y-%m', measurement_date) AS year_month,

        country,
        probe_asn,
        probe_network_name,

        test_name,
        protocol,

        result_state,
        blocking_detail,
        failure_reason,

        is_blocking_signal,

        confidence_score,

        measurement_id,
        observation_id,
        experiment_result_id,

        COALESCE(c.confidence_level, 'NONE') AS confidence_level

    FROM `{{ var.project_id }}.marts.fact_ooni_censorship_signals` AS s
    LEFT JOIN `{{ var.project_id }}.marts.dim_censorship_confidence` AS c
        ON c.min_score IS NOT NULL AND s.confidence_score >= c.min_score
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY s.experiment_result_id
        ORDER BY c.ordinal_rank DESC
    ) = 1
),

aggregated AS (

    SELECT
        month_date,
        year,
        month,
        year_month,

        country,

        test_name,
        protocol,

        COUNT(*) AS total_experiment_results,

        COUNTIF(is_blocking_signal) AS blocking_signal_count,

        COUNTIF(result_state = 'BLOCKED') AS blocked_results,
        COUNTIF(result_state = 'OK') AS ok_results,
        COUNTIF(result_state = 'DOWN') AS down_results,
        -- TD-82 (2026-08-15): 'ERROR' has never been a member of
        -- result_state's accepted values (BLOCKED/OK/DOWN/UNKNOWN, per
        -- int.ooni_experiment_results.sql's own column check) -- this
        -- COUNTIF was permanently, silently zero. Renamed to count the
        -- real fourth state instead, so blocked+ok+down+unknown now sums
        -- to total_experiment_results exactly.
        COUNTIF(result_state = 'UNKNOWN') AS unknown_results,

        COUNT(DISTINCT measurement_id) AS distinct_measurements,
        COUNT(DISTINCT observation_id) AS distinct_observations,
        COUNT(DISTINCT probe_asn) AS distinct_asns,

        -- evidence types: blocking_detail is always a compound 'layer.cause'
        -- string (e.g. 'dns.nxdomain', 'tls.ok') that includes non-blocking
        -- outcomes in the same field, so a prefix match alone would count
        -- every observation of that layer, not just the blocked ones -- must
        -- also require is_blocking_signal (TD-52).
        COUNTIF(STARTS_WITH(blocking_detail, 'dns.') AND is_blocking_signal) AS dns_blocking_events,
        COUNTIF(STARTS_WITH(blocking_detail, 'tcp.') AND is_blocking_signal) AS tcp_blocking_events,
        COUNTIF(STARTS_WITH(blocking_detail, 'tls.') AND is_blocking_signal) AS tls_blocking_events,
        COUNTIF(STARTS_WITH(blocking_detail, 'http.') AND is_blocking_signal) AS http_blocking_events,

        -- confidence bands (thresholds from marts.dim_censorship_confidence, per ADR-0001)
        -- TD-186 / P1B-006 (2026-12-16): blocking signals only, as
        -- features.protocol_daily_signals already counts them. Before this
        -- date the three counts covered every observation, so the ~9.3M OK
        -- rows at confidence 0.70 were counted as "medium-confidence events".
        COUNTIF(is_blocking_signal AND confidence_level = 'HIGH') AS high_confidence_events,
        COUNTIF(is_blocking_signal AND confidence_level = 'MEDIUM') AS medium_confidence_events,
        COUNTIF(is_blocking_signal AND confidence_level IN ('LOW', 'NONE')) AS low_confidence_events,

        SAFE_DIVIDE(
            COUNTIF(is_blocking_signal),
            COUNT(*)
        ) AS blocking_signal_rate,

        SAFE_DIVIDE(
            COUNTIF(result_state = 'BLOCKED'),
            COUNT(*)
        ) AS blocked_result_rate,

        CURRENT_TIMESTAMP() AS extracted_at

    FROM base
    GROUP BY
        month_date,
        year,
        month,
        year_month,
        country,
        test_name,
        protocol
)

SELECT
    *,

    LEAST(
        (blocking_signal_rate * 0.7) +
        (blocked_result_rate * 0.3),
        1.0
    ) AS protocol_interference_intensity

FROM aggregated;
