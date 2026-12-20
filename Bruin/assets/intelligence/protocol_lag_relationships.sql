/* @bruin
name: intelligence.protocol_lag_relationships
type: bq.sql
connection: bigquery-default

tags:
  - intelligence_bq
  - dataset_ooni
  - ooni_intelligence_phase_1

description: |
  OONI-only protocol-to-protocol lag relationships.
  Grain: country x measurement_date x target_protocol x driver_protocol x
  test_family x ASN x lag_days.

  This table identifies whether one protocol's daily anomaly signal moves with
  or ahead of another protocol's anomaly signal. It is not pressure modeling.

  v2 (TD-189, 2026-12-20):
  - TCP is left out. A pair is dropped when the target or the driver protocol
    is tcp: TCP has no blocking state measurable, so it has no correlation
    (every TCP pair row was ZERO_VARIANCE).
  - relationship_sample_count counts the rows in the window where both
    target_anomaly_score and driver_anomaly_score are non-NULL, i.e. the
    pairs CORR actually uses. The minimum of 14 and
    relationship_confidence_score use that count. v1 counted every row in
    the window, NULL scores included.
  - The window is RANGE BETWEEN 30 PRECEDING AND CURRENT ROW, which spans 31
    calendar days; relationship_window_days in the guardrail JSON now says 31
    (v1 said 30 for the same frame).
  - raw_lag_correlation is NULL where CORR returns NaN (a constant series in
    the window); v1 stored NaN.
  - Zero variance is a window standard deviation below 1e-12, the same
    tolerance as features.protocol_daily_signals since TD-188 (v1 tested
    = 0.0).
  - low_sample_flag and sparse_window_flag test the current target and
    driver rows only, not every row in the window.
  Coupling states derived from this table are not shown on any page
  (ADR-0020); the table is kept for reference.

depends:
  - features.protocol_daily_signals
  - features.validate_protocol_daily_signals

materialization:
  type: table
  strategy: create+replace

columns:
  - name: lag_relationship_id
    type: string
    checks:
      - name: not_null
      - name: unique
@bruin */

WITH lag_config AS (
  SELECT 0 AS lag_days UNION ALL
  SELECT 1 UNION ALL
  SELECT 7 UNION ALL
  SELECT 14 UNION ALL
  SELECT 30
),

guardrails AS (
  SELECT
    14 AS min_relationship_sample_count,
    -- The frame below is RANGE BETWEEN 30 PRECEDING AND CURRENT ROW: the
    -- current day plus the 30 before it, 31 calendar days.
    31 AS relationship_window_days,
    0.40 AS moderate_correlation_threshold,
    0.70 AS strong_correlation_threshold
),

features AS (
  SELECT
    measurement_date,
    country,
    protocol,
    test_family,
    asn,
    signal_rate,
    anomaly_score,
    confidence_weighted_interference,
    sample_quality_score,
    low_sample_flag,
    sparse_window_flag,
    zero_variance_flag
  FROM `{{ var.project_id }}.features.protocol_daily_signals`
  -- TCP has no blocking state measurable, so it has no correlation; leaving
  -- it out here drops every pair whose target or driver is tcp.
  WHERE protocol != 'tcp'
),

paired AS (
  SELECT
    target.country,
    target.measurement_date,
    target.protocol AS target_protocol,
    driver.protocol AS driver_protocol,
    target.test_family,
    target.asn,
    lag_config.lag_days,
    target.signal_rate AS target_signal_rate,
    target.anomaly_score AS target_anomaly_score,
    driver.signal_rate AS driver_signal_rate,
    driver.anomaly_score AS driver_anomaly_score,
    target.sample_quality_score AS target_sample_quality_score,
    driver.sample_quality_score AS driver_sample_quality_score,
    target.low_sample_flag OR driver.low_sample_flag AS low_sample_flag,
    target.sparse_window_flag OR driver.sparse_window_flag AS sparse_window_flag,
    target.zero_variance_flag OR driver.zero_variance_flag AS zero_variance_flag,
    guardrails.min_relationship_sample_count,
    guardrails.relationship_window_days,
    guardrails.moderate_correlation_threshold,
    guardrails.strong_correlation_threshold
  FROM features AS target
  CROSS JOIN lag_config
  CROSS JOIN guardrails
  INNER JOIN features AS driver
    ON target.country = driver.country
    AND target.test_family = driver.test_family
    AND target.asn = driver.asn
    AND target.protocol != driver.protocol
    AND driver.measurement_date = DATE_SUB(target.measurement_date, INTERVAL lag_config.lag_days DAY)
),

with_window_stats AS (
  SELECT
    *,
    -- Pairs with both scores non-NULL: the pairs CORR uses.
    COUNTIF(
      target_anomaly_score IS NOT NULL AND driver_anomaly_score IS NOT NULL
    ) OVER relationship_window AS relationship_sample_count,
    STDDEV_SAMP(target_anomaly_score) OVER relationship_window AS target_window_stddev,
    STDDEV_SAMP(driver_anomaly_score) OVER relationship_window AS driver_window_stddev,
    CORR(target_anomaly_score, driver_anomaly_score) OVER relationship_window AS corr_or_nan
  FROM paired
  WINDOW relationship_window AS (
    PARTITION BY country, target_protocol, driver_protocol, test_family, asn, lag_days
    ORDER BY UNIX_DATE(measurement_date)
    RANGE BETWEEN 30 PRECEDING AND CURRENT ROW
  )
),

with_correlation AS (
  SELECT
    *,
    -- CORR returns NaN on a constant series; store NULL instead.
    IF(IS_NAN(corr_or_nan), NULL, corr_or_nan) AS raw_lag_correlation
  FROM with_window_stats
),

guarded AS (
  SELECT
    *,
    relationship_sample_count < min_relationship_sample_count AS insufficient_sample_flag,
    -- Zero variance: below 1e-12, the tolerance features.protocol_daily_signals
    -- uses since TD-188.
    COALESCE(target_window_stddev, 0.0) < 1e-12 OR COALESCE(driver_window_stddev, 0.0) < 1e-12 AS relationship_zero_variance_flag,
    CASE
      WHEN relationship_sample_count < min_relationship_sample_count THEN NULL
      WHEN COALESCE(target_window_stddev, 0.0) < 1e-12 THEN NULL
      WHEN COALESCE(driver_window_stddev, 0.0) < 1e-12 THEN NULL
      -- These flags describe the current target and driver rows only.
      WHEN low_sample_flag OR sparse_window_flag THEN NULL
      ELSE raw_lag_correlation
    END AS guarded_lag_correlation
  FROM with_correlation
)

SELECT
  TO_HEX(MD5(CONCAT(
    country, '|',
    CAST(measurement_date AS STRING), '|',
    target_protocol, '|',
    driver_protocol, '|',
    test_family, '|',
    asn, '|',
    CAST(lag_days AS STRING), '|protocol_lag_relationships_v2'
  ))) AS lag_relationship_id,
  measurement_date,
  country,
  target_protocol,
  driver_protocol,
  test_family,
  asn,
  lag_days,
  target_signal_rate,
  target_anomaly_score,
  driver_signal_rate,
  driver_anomaly_score,
  raw_lag_correlation,
  guarded_lag_correlation,
  ABS(guarded_lag_correlation) AS relationship_strength,
  CASE
    WHEN insufficient_sample_flag THEN 'INSUFFICIENT_DATA'
    WHEN relationship_zero_variance_flag THEN 'ZERO_VARIANCE'
    WHEN low_sample_flag OR sparse_window_flag THEN 'LOW_QUALITY_WINDOW'
    WHEN guarded_lag_correlation >= strong_correlation_threshold THEN 'STRONG_POSITIVE'
    WHEN guarded_lag_correlation >= moderate_correlation_threshold THEN 'MODERATE_POSITIVE'
    WHEN guarded_lag_correlation <= -strong_correlation_threshold THEN 'STRONG_NEGATIVE'
    WHEN guarded_lag_correlation <= -moderate_correlation_threshold THEN 'MODERATE_NEGATIVE'
    -- Defensive: no row reached this branch in v1. The branches above catch
    -- the known routes to a NULL guarded_lag_correlation; this one would
    -- catch any other (for example CORR NULL although each series has
    -- variance on its own).
    WHEN guarded_lag_correlation IS NULL THEN 'UNSTABLE'
    ELSE 'WEAK_OR_NONE'
  END AS relationship_state,
  CASE
    WHEN lag_days = 0 THEN 'SAME_DAY'
    ELSE 'DRIVER_PROTOCOL_LEADS_TARGET'
  END AS lag_direction,
  relationship_sample_count,
  target_window_stddev,
  driver_window_stddev,
  LEAST(
    1.0,
    0.40 * LEAST(1.0, SAFE_DIVIDE(relationship_sample_count, 30.0))
      + 0.30 * COALESCE(target_sample_quality_score, 0.0)
      + 0.30 * COALESCE(driver_sample_quality_score, 0.0)
  ) AS relationship_confidence_score,
  insufficient_sample_flag,
  relationship_zero_variance_flag AS zero_variance_flag,
  low_sample_flag,
  sparse_window_flag,
  TO_JSON_STRING(STRUCT(
    min_relationship_sample_count,
    relationship_window_days,
    moderate_correlation_threshold,
    strong_correlation_threshold
  )) AS intelligence_guardrail_config_json,
  'protocol_lag_relationships_v2' AS intelligence_version,
  CURRENT_TIMESTAMP() AS computed_at
FROM guarded;
