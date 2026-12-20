/* @bruin
name: intelligence.protocol_relationships
type: bq.sql
connection: bigquery-default

tags:
  - intelligence_bq
  - dataset_ooni
  - ooni_intelligence_phase_1

description: |
  Final OONI-only protocol intelligence surface.
  Grain: country x measurement_date x protocol x test_family x ASN.

  This table combines protocol regime classification with the strongest
  observed protocol-to-protocol lag relationship.

  v2 (TD-188, 2026-12-17): intelligence_state, first match wins:
  - NOT_MEASURABLE: protocol_state NO_BLOCKING_STATE_MEASURABLE (TCP).
  - INSUFFICIENT_DATA: LOW_SAMPLE, INSUFFICIENT_BASELINE, ZERO_VARIANCE,
    INVALID_STATISTICS. (v1 listed SPARSE_WINDOW and ZERO_VARIANCE_BASELINE,
    which intelligence.protocol_signal_regimes never emits, so ZERO_VARIANCE
    and INVALID_STATISTICS rows fell through to NO_ACTIVE_ESCALATION or
    COUPLED_WITH_OTHER_PROTOCOL.)
  - COUPLED_PROTOCOL_ESCALATION / ISOLATED_PROTOCOL_ESCALATION:
    SEVERE_ELEVATION, ELEVATED or ONSET_FROM_FLAT_BASELINE, coupled when the
    strongest relationship is STRONG_POSITIVE or MODERATE_POSITIVE.
  - BELOW_BASELINE, then COUPLED_WITH_OTHER_PROTOCOL / NO_ACTIVE_ESCALATION.
    ISOLATED_SIGNAL is not escalation and lands here, like NORMAL_RANGE.
  final_confidence_level is NOT_APPLICABLE whenever the regime's
  confidence_level is (TCP), whatever the relationship score. The
  protocol_relationship_id hash suffix is now v2, so every id changed; no
  asset joins on it. Relationships themselves are computed as before.

  v3 (TD-189, 2026-12-20, ADR-0020):
  - final_confidence_level is the regime's confidence_level, unchanged. The
    relationship no longer modifies it (in v2 a relationship could only keep
    or lower it: HIGH to MEDIUM on 54 rows, MEDIUM to LOW on 8).
  - final_confidence_score is NULL where that level is NOT_APPLICABLE (TCP);
    otherwise the formula is as before.
  - Coupling states (intelligence_state COUPLED_* and ISOLATED_*) are kept in
    this table for reference but are not shown on any page.
  - Follows intelligence.protocol_lag_relationships v2 (pairs counted only
    where both scores are non-NULL; TCP pairs dropped). The
    protocol_relationship_id hash suffix is now v3; no asset joins on it.

depends:
  - intelligence.protocol_signal_regimes
  - intelligence.protocol_lag_relationships

materialization:
  type: table
  strategy: create+replace

columns:
  - name: protocol_relationship_id
    type: string
    checks:
      - name: not_null
      - name: unique
  - name: final_confidence_level
    type: string
    description: The regime's confidence_level from intelligence.protocol_signal_regimes, unchanged. Since v3 the relationship does not modify it.
  - name: final_confidence_score
    type: float
    description: LEAST(1, 0.60 x sample_quality_score + 0.40 x strongest_relationship_confidence_score), NULLs as 0. NULL where final_confidence_level is NOT_APPLICABLE (TCP).
  - name: intelligence_state
    type: string
    description: Regime state combined with the strongest lag relationship (see the description above). The coupling states are kept for reference and are not shown on any page (ADR-0020).
@bruin */

WITH regimes AS (
  SELECT *
  FROM `{{ var.project_id }}.intelligence.protocol_signal_regimes`
),

ranked_relationships AS (
  SELECT
    *,
    ROW_NUMBER() OVER (
      PARTITION BY country, measurement_date, target_protocol, test_family, asn
      ORDER BY
        relationship_strength DESC NULLS LAST,
        relationship_confidence_score DESC NULLS LAST,
        lag_days ASC
    ) AS relationship_rank
  FROM `{{ var.project_id }}.intelligence.protocol_lag_relationships`
  WHERE guarded_lag_correlation IS NOT NULL
),

best_relationship AS (
  SELECT
    country,
    measurement_date,
    target_protocol AS protocol,
    test_family,
    asn,
    driver_protocol AS strongest_driver_protocol,
    lag_days AS strongest_driver_lag_days,
    guarded_lag_correlation AS strongest_lag_correlation,
    relationship_strength AS strongest_relationship_strength,
    relationship_state AS strongest_relationship_state,
    lag_direction AS strongest_lag_direction,
    relationship_confidence_score AS strongest_relationship_confidence_score
  FROM ranked_relationships
  WHERE relationship_rank = 1
)

SELECT
  TO_HEX(MD5(CONCAT(
    r.country, '|',
    CAST(r.measurement_date AS STRING), '|',
    r.protocol, '|',
    r.test_family, '|',
    r.asn, '|protocol_relationships_v3'
  ))) AS protocol_relationship_id,
  r.measurement_date,
  r.country,
  r.protocol,
  r.test_family,
  r.asn,
  r.network_name,
  r.measurement_count,
  r.observation_count,
  r.signal_rate,
  r.confidence_weighted_interference,
  r.baseline_signal_rate_30d,
  r.signal_delta_30d,
  r.signal_zscore_30d,
  r.anomaly_score,
  r.protocol_stress_score,
  r.protocol_state,
  r.baseline_divergence_state,
  COALESCE(b.strongest_driver_protocol, 'none') AS strongest_driver_protocol,
  b.strongest_driver_lag_days,
  b.strongest_lag_correlation,
  b.strongest_relationship_strength,
  COALESCE(b.strongest_relationship_state, 'NO_STABLE_RELATIONSHIP') AS strongest_relationship_state,
  COALESCE(b.strongest_lag_direction, 'NONE') AS strongest_lag_direction,
  b.strongest_relationship_confidence_score,
  -- v3: the regime's level; the relationship does not modify it.
  r.confidence_level AS final_confidence_level,
  IF(
    r.confidence_level = 'NOT_APPLICABLE',
    CAST(NULL AS FLOAT64),
    LEAST(
      1.0,
      0.60 * COALESCE(r.sample_quality_score, 0.0)
        + 0.40 * COALESCE(b.strongest_relationship_confidence_score, 0.0)
    )
  ) AS final_confidence_score,
  CASE
    WHEN r.protocol_state = 'NO_BLOCKING_STATE_MEASURABLE' THEN 'NOT_MEASURABLE'
    WHEN r.protocol_state IN ('LOW_SAMPLE', 'INSUFFICIENT_BASELINE', 'ZERO_VARIANCE', 'INVALID_STATISTICS') THEN 'INSUFFICIENT_DATA'
    WHEN r.protocol_state IN ('SEVERE_ELEVATION', 'ELEVATED', 'ONSET_FROM_FLAT_BASELINE')
      AND COALESCE(b.strongest_relationship_state, '') IN ('STRONG_POSITIVE', 'MODERATE_POSITIVE')
      THEN 'COUPLED_PROTOCOL_ESCALATION'
    WHEN r.protocol_state IN ('SEVERE_ELEVATION', 'ELEVATED', 'ONSET_FROM_FLAT_BASELINE')
      THEN 'ISOLATED_PROTOCOL_ESCALATION'
    WHEN r.protocol_state = 'BELOW_BASELINE' THEN 'BELOW_BASELINE'
    WHEN COALESCE(b.strongest_relationship_state, '') IN ('STRONG_POSITIVE', 'MODERATE_POSITIVE')
      THEN 'COUPLED_WITH_OTHER_PROTOCOL'
    ELSE 'NO_ACTIVE_ESCALATION'
  END AS intelligence_state,
  r.statistical_warning_flags,
  'protocol_relationships_v3' AS intelligence_version,
  CURRENT_TIMESTAMP() AS computed_at
FROM regimes AS r
LEFT JOIN best_relationship AS b
  USING (country, measurement_date, protocol, test_family, asn);
