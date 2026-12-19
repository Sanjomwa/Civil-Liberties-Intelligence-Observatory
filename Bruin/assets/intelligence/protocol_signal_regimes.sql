/* @bruin
name: intelligence.protocol_signal_regimes
type: bq.sql
connection: bigquery-default

tags:
  - intelligence_bq
  - dataset_ooni
  - ooni_intelligence_phase_1

description: |
  OONI-only protocol stress, divergence-from-baseline, and regime
  classification.

  Grain:
  country x measurement_date x protocol x test_family x ASN

  Statistical validity: statistically_valid is FALSE for TCP rows, and for
  rows that are sparse, low-sample, zero-variance or have a NULL z-score.
  guarded_signal_zscore_30d is NULL on every row that is not valid. The z
  thresholds act on signal_zscore_30d, scaled by a floor-protected stddev
  (0.0005), so on a series that is normally zero even one blocked
  observation gives a large z; the guards below keep such rows out of
  ELEVATED and SEVERE_ELEVATION.

  protocol_state (first match wins; baseline_divergence_state uses the
  same first seven labels, then its own divergence bands):
  - NO_BLOCKING_STATE_MEASURABLE: every TCP row. In this data a TCP-level
    block can only appear as a timeout, which is recorded as DOWN, not as a
    blocking signal, so this layer cannot register interference. Not
    evidence that TCP was unaffected. Confidence NOT_APPLICABLE.
  - INSUFFICIENT_BASELINE: fewer than 7 baseline days in the 30-day window.
  - LOW_SAMPLE: fewer than 5 measurements on the day.
  - ONSET_FROM_FLAT_BASELINE: the day rises from a flat history
    (onset_from_flat_flag) with at least 3 blocking-signal observations.
    The typical first day of a block. Confidence MEDIUM. Not statistically
    valid (no spread to scale against), but scored.
  - ISOLATED_SIGNAL: a rise from a flat history, or z >= 2, resting on
    fewer than 3 blocking-signal observations. Confidence LOW; stress 40.
  - ZERO_VARIANCE: a downward deviation from a flat history.
  - INVALID_STATISTICS: no z-score. Unreachable with the current features
    table (a NULL z-score needs a NULL baseline, which means no baseline
    days, so INSUFFICIENT_BASELINE matches first); kept as a defensive
    branch.
  - SEVERE_ELEVATION (z >= 3), ELEVATED (z >= 2), BELOW_BASELINE
    (z <= -2), NORMAL_RANGE.

  protocol_stress_score (0-100) measures rises only:
  100 * max(z, 0) / stress_score_cap_zscore, capped at 100, on statistically
  valid rows. A drop, including every BELOW_BASELINE row, scores 0.
  ONSET_FROM_FLAT_BASELINE carries a fixed 100 and ISOLATED_SIGNAL a fixed
  40 (100 * elevated_zscore_threshold / stress_score_cap_zscore). These two
  are fixed values, not scaled: their z-scores are scaled by the stddev
  floor and are not comparable with other rows. TCP and other rows that are
  not statistically valid have NULL stress.

  v4 (TD-188, 2026-12-17): added NO_BLOCKING_STATE_MEASURABLE,
  ONSET_FROM_FLAT_BASELINE, ISOLATED_SIGNAL and the guardrail
  min_blocking_signals_for_elevation = 3. Confidence, regime_confidence and
  stress are keyed on the final protocol_state, so a sparse or low-sample
  row never takes the onset or isolated values. statistical_warning_flags
  lists the raw feature flags (LOW_SAMPLE, SPARSE_WINDOW, ZERO_VARIANCE,
  INVALID_STATISTICS, HIGH_UNKNOWN_RATE), whatever the final state, plus
  NO_BLOCKING_STATE_MEASURABLE, ONSET_FROM_FLAT_BASELINE and
  ISOLATED_SIGNAL, which follow the final state; an onset row, for
  example, also carries ZERO_VARIANCE.

  v5 (TD-189, 2026-12-19): protocol_stress_score counts rises only (it used
  ABS(z), so a drop scored like a rise), and the onset and isolated values
  are written as the fixed values they were in practice. No state or
  confidence column changed. regime_id's hash suffix changed to v5, so
  every regime_id changed; no asset joins on regime_id.

depends:
  - features.protocol_daily_signals
  - features.validate_protocol_daily_signals

materialization:
  type: table
  strategy: create+replace

columns:
  - name: regime_id
    type: string
    checks:
      - name: not_null
      - name: unique
@bruin */

WITH features AS (
  SELECT *
  FROM `{{ var.project_id }}.features.protocol_daily_signals`
),

guardrails AS (
  SELECT
    14 AS medium_confidence_baseline_days_30d,
    21 AS high_confidence_baseline_days_30d,
    2.0 AS elevated_zscore_threshold,
    3.0 AS severe_zscore_threshold,
    4.0 AS confidence_cap_zscore,
    5.0 AS stress_score_cap_zscore,
    3 AS min_blocking_signals_for_elevation
),

validated AS (
  SELECT
    f.*,

    CASE
      WHEN protocol = 'tcp' THEN FALSE
      WHEN sparse_window_flag THEN FALSE
      WHEN low_sample_flag THEN FALSE
      WHEN zero_variance_flag THEN FALSE
      WHEN signal_zscore_30d IS NULL THEN FALSE
      ELSE TRUE
    END AS statistically_valid

  FROM features f
),

stated AS (
  SELECT
    v.*,
    g.*,

    CASE
      WHEN protocol = 'tcp' THEN 'NO_BLOCKING_STATE_MEASURABLE'
      WHEN sparse_window_flag THEN 'INSUFFICIENT_BASELINE'
      WHEN low_sample_flag THEN 'LOW_SAMPLE'
      WHEN onset_from_flat_flag
           AND blocking_signal_events >= min_blocking_signals_for_elevation
        THEN 'ONSET_FROM_FLAT_BASELINE'
      WHEN onset_from_flat_flag THEN 'ISOLATED_SIGNAL'
      WHEN zero_variance_flag THEN 'ZERO_VARIANCE'
      -- Defensive: unreachable today. A NULL z-score needs a NULL baseline,
      -- i.e. no baseline days, and sparse_window_flag has matched first.
      WHEN signal_zscore_30d IS NULL THEN 'INVALID_STATISTICS'
      WHEN signal_zscore_30d >= elevated_zscore_threshold
           AND blocking_signal_events < min_blocking_signals_for_elevation
        THEN 'ISOLATED_SIGNAL'
      WHEN signal_zscore_30d >= severe_zscore_threshold THEN 'SEVERE_ELEVATION'
      WHEN signal_zscore_30d >= elevated_zscore_threshold THEN 'ELEVATED'
      WHEN signal_zscore_30d <= -elevated_zscore_threshold THEN 'BELOW_BASELINE'
      ELSE 'NORMAL_RANGE'
    END AS protocol_state

  FROM validated v
  CROSS JOIN guardrails g
),

scored AS (
  SELECT
    s.*,

    CASE
      WHEN statistically_valid THEN signal_zscore_30d
      ELSE NULL
    END AS guarded_signal_zscore_30d,

    -- v5: rises only. ONSET and ISOLATED are fixed values, not scaled:
    -- their z-scores rest on the stddev floor.
    CASE
      WHEN protocol_state = 'NO_BLOCKING_STATE_MEASURABLE' THEN NULL
      WHEN protocol_state = 'ISOLATED_SIGNAL' THEN
        100.0 * elevated_zscore_threshold / stress_score_cap_zscore
      WHEN protocol_state = 'ONSET_FROM_FLAT_BASELINE' THEN 100.0
      WHEN statistically_valid THEN
        LEAST(
          100.0,
          100.0 * SAFE_DIVIDE(
            GREATEST(signal_zscore_30d, 0),
            stress_score_cap_zscore
          )
        )
      ELSE NULL
    END AS protocol_stress_score,

    -- The first seven protocol_state labels carry over unchanged.
    CASE
      WHEN protocol_state IN (
        'NO_BLOCKING_STATE_MEASURABLE',
        'INSUFFICIENT_BASELINE',
        'LOW_SAMPLE',
        'ONSET_FROM_FLAT_BASELINE',
        'ISOLATED_SIGNAL',
        'ZERO_VARIANCE',
        'INVALID_STATISTICS'
      ) THEN protocol_state
      WHEN ABS(signal_zscore_30d) >= 3 THEN 'HIGH_DIVERGENCE'
      WHEN ABS(signal_zscore_30d) >= 2 THEN 'MODERATE_DIVERGENCE'
      WHEN ABS(signal_zscore_30d) >= 1 THEN 'LOW_DIVERGENCE'
      ELSE 'ALIGNED_WITH_BASELINE'
    END AS baseline_divergence_state,

    CASE
      WHEN protocol_state = 'NO_BLOCKING_STATE_MEASURABLE' THEN 'NOT_APPLICABLE'
      WHEN protocol_state = 'ONSET_FROM_FLAT_BASELINE' THEN 'MEDIUM'
      WHEN protocol_state = 'ISOLATED_SIGNAL' THEN 'LOW'
      WHEN sparse_window_flag THEN 'LOW'
      WHEN low_sample_flag THEN 'LOW'
      WHEN zero_variance_flag THEN 'LOW'
      WHEN signal_zscore_30d IS NULL THEN 'LOW'
      WHEN high_unknown_flag THEN 'LOW'
      WHEN sample_quality_score >= 0.80
           AND baseline_days_30d >= high_confidence_baseline_days_30d
        THEN 'HIGH'
      WHEN sample_quality_score >= 0.50
           AND baseline_days_30d >= medium_confidence_baseline_days_30d
        THEN 'MEDIUM'
      ELSE 'LOW'
    END AS confidence_level,

    CASE
      WHEN protocol_state = 'NO_BLOCKING_STATE_MEASURABLE' THEN NULL
      WHEN protocol_state = 'ONSET_FROM_FLAT_BASELINE' THEN 0.50
      WHEN protocol_state = 'ISOLATED_SIGNAL' THEN
        IF(
          signal_zscore_30d IS NULL,
          0.20,
          LEAST(
            0.25,
            LEAST(
              1.0,
              (ABS(signal_zscore_30d) / confidence_cap_zscore)
              * sample_quality_score
              * coverage_score
            )
          )
        )
      WHEN sparse_window_flag THEN 0.10
      WHEN low_sample_flag THEN 0.20
      WHEN zero_variance_flag THEN 0.15
      WHEN signal_zscore_30d IS NULL THEN 0.05
      ELSE LEAST(
        1.0,
        (
          ABS(signal_zscore_30d)
          / confidence_cap_zscore
        )
        * sample_quality_score
        * coverage_score
      )
    END AS regime_confidence,

    TO_JSON_STRING(
      STRUCT(
        medium_confidence_baseline_days_30d,
        high_confidence_baseline_days_30d,
        elevated_zscore_threshold,
        severe_zscore_threshold,
        confidence_cap_zscore,
        stress_score_cap_zscore,
        min_blocking_signals_for_elevation
      )
    ) AS intelligence_guardrail_config_json

  FROM stated s
)

SELECT
  TO_HEX(MD5(CONCAT(
    country,'|',
    CAST(measurement_date AS STRING),'|',
    protocol,'|',
    test_family,'|',
    asn,
    '|protocol_signal_regimes_v5'
  ))) AS regime_id,

  measurement_date,
  country,
  protocol,
  test_family,
  asn,
  network_name,

  measurement_count,
  observation_count,
  blocking_signal_events,

  signal_rate,
  confidence_weighted_interference,

  baseline_signal_rate_30d,
  baseline_signal_stddev_30d,
  baseline_days_30d,

  signal_delta_30d,
  signal_zscore_30d,
  guarded_signal_zscore_30d,

  anomaly_score,
  protocol_stress_score,

  protocol_state,
  baseline_divergence_state,

  confidence_level,
  regime_confidence,

  sample_quality_score,

  statistically_valid,

  low_sample_flag,
  sparse_window_flag,
  zero_variance_flag,
  onset_from_flat_flag,
  high_unknown_flag,

  ARRAY_TO_STRING(
    ARRAY(
      SELECT warning
      FROM UNNEST([
        IF(protocol_state = 'NO_BLOCKING_STATE_MEASURABLE','NO_BLOCKING_STATE_MEASURABLE',NULL),
        IF(low_sample_flag,'LOW_SAMPLE',NULL),
        IF(sparse_window_flag,'SPARSE_WINDOW',NULL),
        IF(zero_variance_flag,'ZERO_VARIANCE',NULL),
        IF(protocol_state = 'ONSET_FROM_FLAT_BASELINE','ONSET_FROM_FLAT_BASELINE',NULL),
        IF(protocol_state = 'ISOLATED_SIGNAL','ISOLATED_SIGNAL',NULL),
        IF(signal_zscore_30d IS NULL,'INVALID_STATISTICS',NULL),
        IF(high_unknown_flag,'HIGH_UNKNOWN_RATE',NULL)
      ]) warning
      WHERE warning IS NOT NULL
    ),
    ','
  ) AS statistical_warning_flags,

  intelligence_guardrail_config_json,

  'protocol_signal_regimes_v5' AS intelligence_version,
  CURRENT_TIMESTAMP() AS computed_at

FROM scored;
