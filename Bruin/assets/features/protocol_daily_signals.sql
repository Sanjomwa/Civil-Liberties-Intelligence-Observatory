/* @bruin
name: features.protocol_daily_signals
type: bq.sql
connection: bigquery-default

tags:
  - features_bq
  - dataset_ooni
  - ooni_intelligence_phase_1

description: |
  Deterministic daily OONI protocol signal features.
  Grain: country x measurement_date x protocol x test_family x ASN.

  v3: effective baseline stddev (30d/90d sample with floor); NULL-safe
  GREATEST for BigQuery; zero_variance_flag only for flat-empirical + deviating day.

depends:
  - marts.fact_ooni_censorship_signals
  - marts.dim_censorship_confidence

materialization:
  type: table
  strategy: create+replace

columns:
  - name: feature_id
    type: string
    description: MD5 hash (hex) of country, measurement_date, protocol, test_family and asn joined with '|'. Unique per row.
    checks:
      - name: not_null
      - name: unique
  - name: measurement_date
    type: date
    description: UTC calendar date the observations were measured. Part of the grain.
    checks:
      - name: not_null
  - name: country
    type: string
    description: Two-letter ISO 3166-1 country code of the probes. Part of the grain.
    checks:
      - name: not_null
  - name: protocol
    type: string
    description: Protocol layer of the observations. One of dns, tcp, tls, http. Part of the grain.
    checks:
      - name: not_null
      - name: accepted_values
        value: [dns, http, tcp, tls]
  - name: test_family
    type: string
    description: Group of OONI tests. web (web_connectivity), messaging (whatsapp, telegram, signal, facebook_messenger), circumvention (tor, psiphon), dns (dnscheck); any other test appears under its own lower-cased name. Part of the grain.
  - name: asn
    type: string
    description: Autonomous system number of the probe's network as text, or 'unknown' when absent. Part of the grain.
  - name: feature_grain
    type: string
    description: Constant 'country_date_protocol_test_family_asn', naming the row grain.
    checks:
      - name: not_null
  - name: measurement_count
    type: integer
    description: Distinct measurements in the group.
  - name: observation_count
    type: integer
    description: Observation rows in the group, after the zero-accuracy filter applied upstream.
  - name: distinct_observation_count
    type: integer
    description: Distinct observation identifiers in the group.
  - name: ok_events
    type: integer
    description: Observations with result_state OK.
  - name: blocked_events
    type: integer
    description: Observations with result_state BLOCKED.
  - name: down_events
    type: integer
    description: Observations with result_state DOWN (NXDOMAIN or timeout).
  - name: unknown_events
    type: integer
    description: Observations with result_state UNKNOWN.
  - name: dns_bogon_events
    type: integer
    description: Observations with blocking_detail dns.bogon or dns.bogon_probe_reported (a bogon answer, or the probe's own bogon verdict).
  - name: dns_nxdomain_events
    type: integer
    description: Observations with blocking_detail dns.nxdomain.
  - name: tcp_reset_events
    type: integer
    description: Observations with blocking_detail tcp.rst (connection reset).
  - name: tcp_timeout_events
    type: integer
    description: Observations with blocking_detail tcp.timeout.
  - name: tls_reset_events
    type: integer
    description: Observations with blocking_detail tls.rst (connection reset during the TLS handshake).
  - name: tls_handshake_failure_events
    type: integer
    description: Observations with a tls.* blocking_detail other than tls.ok and tls.rst.
  - name: http_451_events
    type: integer
    description: Observations with blocking_detail http.451 (HTTP 451, unavailable for legal reasons).
  - name: http_error_events
    type: integer
    description: Observations with an http.* blocking_detail other than http.ok and http.451.
  - name: avg_confidence_score
    type: float
    description: Mean observation confidence_score in the group (NULL scores count as 0), between 0 and 1.
  - name: avg_measurement_confidence
    type: float
    description: Mean over the group's measurements of each measurement's mean observation confidence_score, between 0 and 1.
  - name: high_confidence_blocked_events
    type: integer
    description: Blocking-signal observations whose confidence_score maps to level HIGH in marts.dim_censorship_confidence.
  - name: medium_confidence_blocked_events
    type: integer
    description: Blocking-signal observations whose confidence_score maps to level MEDIUM in marts.dim_censorship_confidence.
  - name: low_confidence_blocked_events
    type: integer
    description: Blocking-signal observations whose confidence_score maps to level LOW in marts.dim_censorship_confidence.
  - name: blocked_rate_observation_weighted
    type: float
    description: Blocking-signal observations divided by observation_count, between 0 and 1.
  - name: blocked_rate_measurement_weighted
    type: float
    description: Measurements with at least one blocking-signal observation divided by measurement_count, between 0 and 1.
  - name: unknown_rate
    type: float
    description: unknown_events divided by observation_count, between 0 and 1.
  - name: down_rate
    type: float
    description: down_events divided by observation_count, between 0 and 1.
  - name: confidence_weighted_interference
    type: float
    description: Sum of confidence_score over blocking-signal observations divided by observation_count, between 0 and 1.
  - name: signal_rate
    type: float
    description: The day's headline interference rate; equal to confidence_weighted_interference. The series the baselines, delta and z-score are computed on.
  - name: baseline_signal_rate_30d
    type: float
    description: Mean signal_rate over the same country, protocol, test_family and asn in the 30 days before this date (this date excluded). NULL when there are no prior days.
  - name: baseline_signal_stddev_30d
    type: float
    description: Sample standard deviation of signal_rate over the same 30 prior days. NULL with fewer than two prior days.
  - name: baseline_days_30d
    type: integer
    description: Number of prior days with a signal_rate within the 30-day window.
  - name: baseline_signal_rate_90d
    type: float
    description: Mean signal_rate over the 90 days before this date (this date excluded).
  - name: baseline_signal_stddev_90d
    type: float
    description: Sample standard deviation of signal_rate over the same 90 prior days. NULL with fewer than two prior days.
  - name: baseline_days_90d
    type: integer
    description: Number of prior days with a signal_rate within the 90-day window.
  - name: baseline_signal_stddev_effective
    type: float
    description: Standard deviation used to scale the z-score. The 30-day value if non-zero, else the 90-day value if non-zero, else 0, but never below the floor of 0.0005.
  - name: signal_delta_30d
    type: float
    description: signal_rate minus baseline_signal_rate_30d. NULL when there is no 30-day baseline.
  - name: signal_zscore_30d
    type: float
    description: signal_delta_30d divided by baseline_signal_stddev_effective. Signed.
  - name: anomaly_score
    type: float
    description: Absolute value of signal_zscore_30d.
  - name: coverage_score
    type: float
    description: measurement_count divided by a target of 30 measurements per day, capped at 1.
  - name: sample_quality_score
    type: float
    description: Weighted sample-quality score capped at 1. 0.50 times coverage_score, plus 0.30 times observation_count over a target of 100 (capped at 1), plus 0.20 times (1 minus unknown_rate).
  - name: low_sample_flag
    type: boolean
    description: TRUE when measurement_count is below 5.
  - name: sparse_window_flag
    type: boolean
    description: TRUE when baseline_days_30d is below 7 (a NULL count counts as 0).
  - name: zero_variance_flag
    type: boolean
    description: TRUE when both the 30-day and 90-day baseline standard deviations are 0 or NULL and signal_rate still differs from baseline_signal_rate_30d by more than 1e-9. A deviation measured against a flat history.
  - name: high_unknown_flag
    type: boolean
    description: TRUE when unknown_rate is 0.50 or higher.
  - name: guardrail_config_json
    type: string
    description: JSON object recording the thresholds used for the flags and scores in this row (minimum measurements per day, minimum baseline days, targets, standard-deviation floor, equality tolerance).
  - name: feature_version
    type: string
    description: Version label of the feature logic, 'protocol_daily_signals_v3'.
  - name: computed_at
    type: timestamp
    description: Time this table was built (UTC).
  - name: network_name
    type: string
    description: |
      The probe-reported network name for this row's ASN on this day, the
      same for all of the ASN's rows that day. When probes reported
      different names, the most frequently reported non-NULL name that day
      is used, ties broken by the lexicographically smallest name (TD-166).
      NULL only when no probe on the ASN reported a name that day.
@bruin */

WITH source_events AS (
  SELECT
    measurement_date,
    country,
    LOWER(protocol) AS protocol,
    CASE
      WHEN LOWER(test_name) IN ('web_connectivity') THEN 'web'
      WHEN LOWER(test_name) IN ('whatsapp', 'telegram', 'signal', 'facebook_messenger') THEN 'messaging'
      WHEN LOWER(test_name) IN ('tor', 'psiphon') THEN 'circumvention'
      WHEN LOWER(test_name) IN ('dnscheck') THEN 'dns'
      ELSE COALESCE(LOWER(test_name), 'unknown')
    END AS test_family,
    COALESCE(CAST(probe_asn AS STRING), 'unknown') AS asn,
    probe_network_name AS network_name,
    measurement_id,
    observation_id,
    result_state,
    is_blocking_signal,
    blocking_detail,
    SAFE_CAST(confidence_score AS FLOAT64) AS confidence_score
  FROM `{{ var.project_id }}.marts.fact_ooni_censorship_signals`
  WHERE measurement_date IS NOT NULL
    AND country IS NOT NULL
    AND protocol IS NOT NULL
),

source_events_with_confidence AS (
  SELECT
    e.*,
    COALESCE(c.confidence_level, 'NONE') AS confidence_level
  FROM source_events AS e
  LEFT JOIN `{{ var.project_id }}.marts.dim_censorship_confidence` AS c
    ON c.min_score IS NOT NULL AND e.confidence_score >= c.min_score
  QUALIFY ROW_NUMBER() OVER (
    PARTITION BY e.protocol, e.observation_id, e.measurement_id
    ORDER BY c.ordinal_rank DESC
  ) = 1
),

feature_thresholds AS (
  SELECT
    5 AS min_measurements_per_day,
    7 AS min_baseline_days_30d,
    30.0 AS target_measurements_per_day,
    100.0 AS target_observations_per_day,
    0.0005 AS baseline_stddev_floor,
    1e-9 AS rate_equality_tolerance
),

measurement_rollup AS (
  SELECT
    measurement_date,
    country,
    protocol,
    test_family,
    asn,
    measurement_id,
    MAX(IF(is_blocking_signal, 1, 0)) AS measurement_has_blocking_signal,
    AVG(COALESCE(confidence_score, 0.0)) AS measurement_avg_confidence
  FROM source_events_with_confidence
  GROUP BY
    measurement_date,
    country,
    protocol,
    test_family,
    asn,
    measurement_id
),

daily_observation_features AS (
  SELECT
    measurement_date,
    country,
    protocol,
    test_family,
    asn,
    COUNT(*) AS observation_count,
    COUNT(DISTINCT observation_id) AS distinct_observation_count,
    COUNTIF(result_state = 'OK') AS ok_events,
    COUNTIF(result_state = 'BLOCKED') AS blocked_events,
    COUNTIF(result_state = 'DOWN') AS down_events,
    COUNTIF(result_state = 'UNKNOWN') AS unknown_events,
    -- TD-55 (2026-07-06): 'dns.bogon_probe_reported' is the probe
    -- engine's own bogon verdict (answers discarded by the probe, so the
    -- upstream answer-regex path can't label it 'dns.bogon'). Both are
    -- bogon evidence; count both.
    COUNTIF(blocking_detail IN ('dns.bogon', 'dns.bogon_probe_reported')) AS dns_bogon_events,
    COUNTIF(blocking_detail = 'dns.nxdomain') AS dns_nxdomain_events,
    COUNTIF(blocking_detail = 'tcp.rst') AS tcp_reset_events,
    COUNTIF(blocking_detail = 'tcp.timeout') AS tcp_timeout_events,
    COUNTIF(blocking_detail = 'tls.rst') AS tls_reset_events,
    COUNTIF(STARTS_WITH(blocking_detail, 'tls.') AND blocking_detail NOT IN ('tls.ok', 'tls.rst')) AS tls_handshake_failure_events,
    COUNTIF(blocking_detail = 'http.451') AS http_451_events,
    COUNTIF(STARTS_WITH(blocking_detail, 'http.') AND blocking_detail NOT IN ('http.ok', 'http.451')) AS http_error_events,
    AVG(COALESCE(confidence_score, 0.0)) AS avg_confidence_score,
    COUNTIF(is_blocking_signal AND confidence_level = 'HIGH') AS high_confidence_blocked_events,
    COUNTIF(is_blocking_signal AND confidence_level = 'MEDIUM') AS medium_confidence_blocked_events,
    COUNTIF(is_blocking_signal AND confidence_level = 'LOW') AS low_confidence_blocked_events,
    SAFE_DIVIDE(COUNTIF(is_blocking_signal), COUNT(*)) AS blocked_rate_observation_weighted,
    SAFE_DIVIDE(COUNTIF(result_state = 'UNKNOWN'), COUNT(*)) AS unknown_rate,
    SAFE_DIVIDE(COUNTIF(result_state = 'DOWN'), COUNT(*)) AS down_rate,
    SAFE_DIVIDE(
      SUM(IF(is_blocking_signal, COALESCE(confidence_score, 0.0), 0.0)),
      NULLIF(COUNT(*), 0)
    ) AS confidence_weighted_interference
  FROM source_events_with_confidence
  GROUP BY
    measurement_date,
    country,
    protocol,
    test_family,
    asn
),

-- TD-166 (2026-12-02): network_name chosen deterministically.
-- Probes on one ASN can report different names on the same day (e.g.
-- "Wananchi Group (K) LTD" vs "Wananchi Group (Kenya) Limited"); the
-- earlier ANY_VALUE(network_name) picked one arbitrarily, so identical
-- rebuilds could disagree. Rule: one name per ASN per day (shared by all of
-- that ASN-day's protocol x test_family rows; the output grain is unchanged):
-- the most frequently reported non-NULL name that day; ties go to the
-- lexicographically smallest name; NULL only when every report is NULL
-- (same NULL behaviour as ANY_VALUE).
daily_network_name AS (
  SELECT
    measurement_date,
    country,
    asn,
    network_name
  FROM (
    SELECT
      measurement_date,
      country,
      asn,
      network_name,
      COUNT(*) AS name_reports
    FROM source_events_with_confidence
    WHERE network_name IS NOT NULL
    GROUP BY
      measurement_date,
      country,
      asn,
      network_name
  )
  QUALIFY ROW_NUMBER() OVER (
    PARTITION BY measurement_date, country, asn
    ORDER BY name_reports DESC, network_name ASC
  ) = 1
),

daily_measurement_features AS (
  SELECT
    measurement_date,
    country,
    protocol,
    test_family,
    asn,
    COUNT(DISTINCT measurement_id) AS measurement_count,
    SAFE_DIVIDE(SUM(measurement_has_blocking_signal), COUNT(DISTINCT measurement_id)) AS blocked_rate_measurement_weighted,
    AVG(measurement_avg_confidence) AS avg_measurement_confidence
  FROM measurement_rollup
  GROUP BY
    measurement_date,
    country,
    protocol,
    test_family,
    asn
),

daily_features AS (
  SELECT
    o.measurement_date,
    o.country,
    o.protocol,
    o.test_family,
    o.asn,
    n.network_name,
    m.measurement_count,
    o.observation_count,
    o.distinct_observation_count,
    o.ok_events,
    o.blocked_events,
    o.down_events,
    o.unknown_events,
    o.dns_bogon_events,
    o.dns_nxdomain_events,
    o.tcp_reset_events,
    o.tcp_timeout_events,
    o.tls_reset_events,
    o.tls_handshake_failure_events,
    o.http_451_events,
    o.http_error_events,
    o.avg_confidence_score,
    m.avg_measurement_confidence,
    o.high_confidence_blocked_events,
    o.medium_confidence_blocked_events,
    o.low_confidence_blocked_events,
    o.blocked_rate_observation_weighted,
    m.blocked_rate_measurement_weighted,
    o.unknown_rate,
    o.down_rate,
    o.confidence_weighted_interference,
    o.confidence_weighted_interference AS signal_rate
  FROM daily_observation_features AS o
  INNER JOIN daily_measurement_features AS m
    USING (measurement_date, country, protocol, test_family, asn)
  LEFT JOIN daily_network_name AS n
    USING (measurement_date, country, asn)
),

with_baselines AS (
  SELECT
    *,
    AVG(signal_rate) OVER feature_30d_prior AS baseline_signal_rate_30d,
    STDDEV_SAMP(signal_rate) OVER feature_30d_prior AS baseline_signal_stddev_30d,
    COUNT(signal_rate) OVER feature_30d_prior AS baseline_days_30d,
    AVG(signal_rate) OVER feature_90d_prior AS baseline_signal_rate_90d,
    STDDEV_SAMP(signal_rate) OVER feature_90d_prior AS baseline_signal_stddev_90d,
    COUNT(signal_rate) OVER feature_90d_prior AS baseline_days_90d
  FROM daily_features
  WINDOW
    feature_30d_prior AS (
      PARTITION BY country, protocol, test_family, asn
      ORDER BY UNIX_DATE(measurement_date)
      RANGE BETWEEN 30 PRECEDING AND 1 PRECEDING
    ),
    feature_90d_prior AS (
      PARTITION BY country, protocol, test_family, asn
      ORDER BY UNIX_DATE(measurement_date)
      RANGE BETWEEN 90 PRECEDING AND 1 PRECEDING
    )
),

with_effective_variance AS (
  SELECT
    b.*,
    GREATEST(
      COALESCE(NULLIF(b.baseline_signal_stddev_30d, 0), NULLIF(b.baseline_signal_stddev_90d, 0), 0),
      t.baseline_stddev_floor
    ) AS baseline_signal_stddev_effective
  FROM with_baselines AS b
  CROSS JOIN feature_thresholds AS t
)

SELECT
  TO_HEX(MD5(CONCAT(
    country, '|',
    CAST(measurement_date AS STRING), '|',
    protocol, '|',
    test_family, '|',
    asn
  ))) AS feature_id,
  measurement_date,
  country,
  protocol,
  test_family,
  asn,
  'country_date_protocol_test_family_asn' AS feature_grain,
  network_name,
  measurement_count,
  observation_count,
  distinct_observation_count,
  ok_events,
  blocked_events,
  down_events,
  unknown_events,
  dns_bogon_events,
  dns_nxdomain_events,
  tcp_reset_events,
  tcp_timeout_events,
  tls_reset_events,
  tls_handshake_failure_events,
  http_451_events,
  http_error_events,
  avg_confidence_score,
  avg_measurement_confidence,
  high_confidence_blocked_events,
  medium_confidence_blocked_events,
  low_confidence_blocked_events,
  blocked_rate_observation_weighted,
  blocked_rate_measurement_weighted,
  unknown_rate,
  down_rate,
  confidence_weighted_interference,
  signal_rate,
  baseline_signal_rate_30d,
  baseline_signal_stddev_30d,
  baseline_days_30d,
  baseline_signal_rate_90d,
  baseline_signal_stddev_90d,
  baseline_days_90d,
  baseline_signal_stddev_effective,
  signal_rate - baseline_signal_rate_30d AS signal_delta_30d,
  SAFE_DIVIDE(
    signal_rate - baseline_signal_rate_30d,
    baseline_signal_stddev_effective
  ) AS signal_zscore_30d,
  ABS(SAFE_DIVIDE(
    signal_rate - baseline_signal_rate_30d,
    baseline_signal_stddev_effective
  )) AS anomaly_score,
  LEAST(1.0, SAFE_DIVIDE(measurement_count, target_measurements_per_day)) AS coverage_score,
  LEAST(
    1.0,
    0.50 * LEAST(1.0, SAFE_DIVIDE(measurement_count, target_measurements_per_day))
      + 0.30 * LEAST(1.0, SAFE_DIVIDE(observation_count, target_observations_per_day))
      + 0.20 * (1.0 - COALESCE(unknown_rate, 0.0))
  ) AS sample_quality_score,
  measurement_count < min_measurements_per_day AS low_sample_flag,
  COALESCE(baseline_days_30d, 0) < min_baseline_days_30d AS sparse_window_flag,
  (
    (COALESCE(baseline_signal_stddev_30d, 0) = 0 OR baseline_signal_stddev_30d IS NULL)
    AND (COALESCE(baseline_signal_stddev_90d, 0) = 0 OR baseline_signal_stddev_90d IS NULL)
    AND ABS(signal_rate - COALESCE(baseline_signal_rate_30d, signal_rate)) > rate_equality_tolerance
  ) AS zero_variance_flag,
  COALESCE(unknown_rate, 0.0) >= 0.50 AS high_unknown_flag,
  TO_JSON_STRING(STRUCT(
    min_measurements_per_day,
    min_baseline_days_30d,
    target_measurements_per_day,
    target_observations_per_day,
    baseline_stddev_floor,
    rate_equality_tolerance
  )) AS guardrail_config_json,
  'protocol_daily_signals_v3' AS feature_version,
  CURRENT_TIMESTAMP() AS computed_at
FROM with_effective_variance
CROSS JOIN feature_thresholds;