/* @bruin
tags:
  - reporting

name: reporting.mart_protocol_interference_trends
type: bq.sql
connection: bigquery-default

description: |
  Protocol-level interference trends (Kenya). Grain: date_key x protocol.

  v5: observation-weighted anomaly_score; regime rollup uses observation mass
  (thresholds in rollup_thresholds) so sparse tails do not erase protocol-day
  signal when most volume is reliable.

  v6 (TD-49, 2026-07-06): the regime rollup's share denominators are now
  computed PER test_family, never pooled across families. TD-54's measured
  finding: pooling dnscheck's dedicated high-volume, near-zero-signal DNS
  observations (test_family='dns', recovered by TD-47) into the same
  denominator as the DNS-layer checks embedded in app tests
  (test_family='messaging'/'circumvention') one-directionally dilutes real
  app-blocking shares below the fixed thresholds -- in the Finance Bill
  2024 simulation, two ELEVATED days flipped to NORMAL and 06-23's severe
  margin thinned 0.041->0.016 from volume asymmetry alone. Semantics now:
  - severe_obs_share / elevated_obs_share = MAX across families of that
    family's own within-family share. protocol_state fires iff some
    family crosses the threshold within its own volume ("is any kind of
    testing of this protocol layer showing elevated blocking"), so
    `severe_obs_share >= severe_obs_share_min` remains equivalent to
    SEVERE_ELEVATION, as before -- but a high-volume quiet family can no
    longer mask a small loud one.
  - insufficient_obs_share = MIN across families; INSUFFICIENT_DATA fires
    only when EVERY family's volume is majority-insufficient (one family
    having thin data must not label the protocol insufficient while
    another family has good data, and vice versa).
  - state_driving_family (new column) names which test_family triggered
    the protocol_state; confidence_level and regime_confidence now come
    from that driving family rather than a pooled blend (dnscheck's bulk
    sits at MEDIUM confidence and was diluting/inflating the pooled bands).
    In v6 and v7 that was still the whole family's confidence, so on an
    escalated day it described mostly the family's normal rows; v8 takes
    it from the escalated cells (see below).
  - protocol_stress_score was MAX across every cell of every family; v8
    changes this (see below).
  The feature_daily CTE's continuous descriptive rates (signal_rate etc.)
  remain deliberately observation-weighted across families: they are
  volume-honest descriptions of all traffic at that layer, not threshold
  classifications; per-family rates live in features.protocol_daily_signals
  and per-app rates in marts.fact_protocol_blocking_summary /
  reporting.mart_pressure_attribution_ooni_daily.

  v7 (TD-188, 2026-12-17): follows intelligence.protocol_signal_regimes v4.
  - ONSET_FROM_FLAT_BASELINE rows count as elevated observations (an onset
    is an elevation from a flat baseline).
  - ISOLATED_SIGNAL rows count in none of the elevated, severe or
    insufficient buckets.
  - NO_BLOCKING_STATE_MEASURABLE rows are counted per family as
    obs_not_measurable. When every family on a date x protocol is wholly
    not measurable (today: every TCP date), protocol_state is
    NO_BLOCKING_STATE_MEASURABLE, trend_state NOT_MEASURABLE,
    confidence_level NOT_APPLICABLE and regime_confidence NULL;
    state_driving_family is the highest-volume family.
  - NOT_APPLICABLE confidence counts as neither HIGH nor MEDIUM in
    family_confidence_level, as before.

  v8 (TD-189, 2026-12-19):
  - Network count. A cell is one network (ASN) in one test family on one
    day. When the severe or elevated share fires, the driving family is
    chosen as before; the day is SEVERE_ELEVATION / ELEVATED only when 2
    or more networks in that family are escalated (SEVERE_ELEVATION,
    ELEVATED or ONSET_FROM_FLAT_BASELINE). With exactly 1, protocol_state
    and trend_state are SINGLE_NETWORK_ANOMALY: real at that network, not
    evidence of a protocol-wide change. escalation_level (SEVERE /
    ELEVATED, NULL otherwise) keeps the level on both kinds of day.
    escalated_networks and measured_networks (networks not
    INSUFFICIENT_BASELINE, LOW_SAMPLE or NO_BLOCKING_STATE_MEASURABLE) are
    for the driving family.
  - The elevated share counts SEVERE_ELEVATION rows too ("elevated or
    worse"), so the elevated threshold can no longer miss a day whose
    escalated rows are split between the two states.
  - protocol_stress_score comes from the cells that set the state: on an
    escalated or single-network day, the MAX over the driving family's
    escalated cells; on any other day, the MAX over the driving family's
    cells, excluding ISOLATED_SIGNAL and NULL stress. Regimes v5 stress
    counts rises only.
  - confidence_level and regime_confidence: on an escalated or
    single-network day they come from the driving family's escalated cells
    only (level HIGH when at least half of those cells' observations are in
    HIGH-confidence rows, MEDIUM when HIGH + MEDIUM reach half, else LOW;
    regime_confidence is their observation-weighted mean). INSUFFICIENT_DATA
    days are always LOW. NORMAL_RANGE and BELOW_BASELINE days keep the
    whole-driving-family method; NO_BLOCKING_STATE_MEASURABLE is unchanged.
  - rolling_baseline and anomaly_delta divide by the observations of rows
    with a baseline only, as anomaly_score already did.

  v9 (TD-189, 2026-12-20): on a day that is not escalated or single-network,
  protocol_stress_score is the MAX over the driving family's cells
  excluding ISOLATED_SIGNAL, SEVERE_ELEVATION, ELEVATED,
  ONSET_FROM_FLAT_BASELINE and NULL stress. In v8 an escalated cell whose
  family share stayed below the threshold could set a NORMAL day's stress
  (http, 2024-11-15: 51.2). Escalated and single-network days are
  unchanged.

depends:
  - features.protocol_daily_signals
  - features.validate_protocol_daily_signals
  - intelligence.protocol_signal_regimes
  - intelligence.validate_ooni_intelligence_contracts
  - marts.dim_dates

materialization:
  type: table
  strategy: create+replace

columns:
  - name: date_key
    type: date
    description: Calendar date, from marts.dim_dates. Part of the grain (date_key, protocol).
    checks:
      - name: not_null
  - name: protocol
    type: string
    description: Protocol layer, from features.protocol_daily_signals. Part of the grain.
    checks:
      - name: not_null

custom_checks:
  - name: one_row_per_date_and_protocol
    description: TD-171. The documented grain (date_key, protocol) is unique. Must stay 0.
    query: |
      SELECT COUNT(*) - COUNT(DISTINCT TO_JSON_STRING(STRUCT(date_key, protocol)))
      FROM `{{ var.project_id }}.reporting.mart_protocol_interference_trends`
    value: 0
  - name: escalated_days_have_an_escalated_network
    description: TD-189. Every day with an escalation_level has at least one escalated network in the driving family, and only SINGLE_NETWORK_ANOMALY days have exactly one. Since TD-194 also, every day has a protocol_state, and the level is set on escalated and single-network days and on no other. Must stay 0.
    query: |
      SELECT COUNTIF(
        protocol_state IS NULL
        OR (protocol_state IN ('SEVERE_ELEVATION', 'ELEVATED', 'SINGLE_NETWORK_ANOMALY')) != (escalation_level IS NOT NULL)
        OR (escalation_level IS NOT NULL AND (escalated_networks IS NULL OR escalated_networks < 1))
        OR ((protocol_state = 'SINGLE_NETWORK_ANOMALY') != (escalation_level IS NOT NULL AND escalated_networks = 1))
      )
      FROM `{{ var.project_id }}.reporting.mart_protocol_interference_trends`
    value: 0
  - name: volumes_match_daily_signals_by_protocol_and_month
    description: TD-194. Counts the groups of protocol and month that are only here or only in features.protocol_daily_signals, or where the days' measurement or observation volumes don't add up to that table's; 1 when both are empty. Must stay 0.
    query: |
      WITH here AS (
        SELECT
          IFNULL(protocol, 'none') AS protocol,
          IFNULL(FORMAT_DATE('%Y-%m', date_key), 'none') AS month,
          SUM(measurement_volume) AS measurements,
          SUM(observation_volume) AS observations
        FROM `{{ var.project_id }}.reporting.mart_protocol_interference_trends`
        GROUP BY 1, 2
      ),
      source AS (
        SELECT
          IFNULL(protocol, 'none') AS protocol,
          IFNULL(FORMAT_DATE('%Y-%m', measurement_date), 'none') AS month,
          SUM(measurement_count) AS measurements,
          SUM(observation_count) AS observations
        FROM `{{ var.project_id }}.features.protocol_daily_signals`
        WHERE country = '{{ var.iso2 }}'
        GROUP BY 1, 2
      )
      SELECT
        COUNTIF(
          here.measurements IS NULL
          OR here.observations IS NULL
          OR here.measurements IS DISTINCT FROM source.measurements
          OR here.observations IS DISTINCT FROM source.observations
        ) + IF(COUNT(*) = 0, 1, 0)
      FROM here
      FULL OUTER JOIN source USING (protocol, month)
    value: 0
@bruin */

-- Every threshold below is a design choice without a statistical
-- derivation.
WITH rollup_thresholds AS (
  SELECT
    -- Share of a family's observations in SEVERE_ELEVATION rows at which
    -- the day is severe. Lower than the elevated threshold, so a day can
    -- be severe on a smaller share than it needs to be elevated.
    0.01 AS severe_obs_share_min,
    -- Share of a family's observations in SEVERE_ELEVATION, ELEVATED or
    -- ONSET_FROM_FLAT_BASELINE rows at which the day is elevated. Also the
    -- BELOW_BASELINE share threshold.
    0.02 AS elevated_obs_share_min,
    -- Share of observations in insufficient-evidence rows at which a
    -- family counts as insufficient; every family must reach it for
    -- INSUFFICIENT_DATA.
    0.50 AS insufficient_obs_share_min,
    -- Whole-family confidence (NORMAL_RANGE and BELOW_BASELINE days):
    -- HIGH when this share of the family's observations is in HIGH rows.
    0.30 AS high_confidence_obs_share_min,
    -- Whole-family confidence: MEDIUM when this share is in HIGH or
    -- MEDIUM rows.
    0.15 AS medium_confidence_obs_share_min,
    -- Escalated-cell confidence (escalated and single-network days): HIGH
    -- when this share of the escalated cells' observations is in HIGH
    -- rows, MEDIUM when HIGH + MEDIUM reach it.
    0.50 AS escalated_confidence_obs_share_min,
    -- Escalated networks in the driving family needed for a protocol-level
    -- state; with fewer the day is SINGLE_NETWORK_ANOMALY.
    2 AS min_escalated_networks
),

feature_daily AS (
  SELECT
    measurement_date,
    protocol,
    SUM(measurement_count) AS measurement_volume,
    SUM(observation_count) AS observation_volume,
    SAFE_DIVIDE(
      SUM(signal_rate * observation_count),
      NULLIF(SUM(observation_count), 0)
    ) AS signal_rate,
    SAFE_DIVIDE(
      SUM(confidence_weighted_interference * observation_count),
      NULLIF(SUM(observation_count), 0)
    ) AS confidence_weighted_interference,
    SAFE_DIVIDE(
      SUM((unknown_rate + down_rate) * observation_count),
      NULLIF(SUM(observation_count), 0)
    ) AS protocol_failure_distribution,
    -- TD-189 (v8): rows with no baseline are left out of the denominator
    -- as well as the numerator, as for anomaly_score.
    SAFE_DIVIDE(
      SUM(IF(baseline_signal_rate_30d IS NOT NULL, baseline_signal_rate_30d * observation_count, 0)),
      NULLIF(SUM(IF(baseline_signal_rate_30d IS NOT NULL, observation_count, 0)), 0)
    ) AS rolling_baseline,
    SAFE_DIVIDE(
      SUM(IF(baseline_signal_rate_30d IS NOT NULL, signal_delta_30d * observation_count, 0)),
      NULLIF(SUM(IF(baseline_signal_rate_30d IS NOT NULL, observation_count, 0)), 0)
    ) AS anomaly_delta,
    SAFE_DIVIDE(
      SUM(IF(anomaly_score IS NOT NULL, anomaly_score * observation_count, 0)),
      NULLIF(SUM(IF(anomaly_score IS NOT NULL, observation_count, 0)), 0)
    ) AS anomaly_score,
    SAFE_DIVIDE(
      SUM(sample_quality_score * observation_count),
      NULLIF(SUM(observation_count), 0)
    ) AS sample_quality_score,
    COUNTIF(low_sample_flag) AS low_sample_feature_rows,
    COUNTIF(sparse_window_flag) AS sparse_window_feature_rows,
    COUNTIF(zero_variance_flag) AS zero_variance_feature_rows,
    ANY_VALUE(feature_version) AS feature_version
  FROM `{{ var.project_id }}.features.protocol_daily_signals`
  WHERE country = '{{ var.iso2 }}'
  GROUP BY measurement_date, protocol
),

regime_cell AS (
  SELECT
    measurement_date,
    protocol,
    test_family,
    asn,
    protocol_state,
    protocol_state IN (
      'SEVERE_ELEVATION',
      'ELEVATED',
      'ONSET_FROM_FLAT_BASELINE'
    ) AS is_escalated,
    confidence_level,
    regime_confidence,
    protocol_stress_score,
    observation_count,
    intelligence_version
  FROM `{{ var.project_id }}.intelligence.protocol_signal_regimes`
  WHERE country = '{{ var.iso2 }}'
),

-- TD-49: aggregate WITHIN each test_family first. A family's shares are
-- of its own volume only -- dnscheck's dedicated 'dns' family volume
-- never enters the denominator of messaging/circumvention's embedded
-- DNS checks, and vice versa.
regime_family_agg AS (
  SELECT
    measurement_date,
    protocol,
    test_family,
    SUM(observation_count) AS obs_total,
    SUM(
      IF(
        protocol_state IN (
          'LOW_SAMPLE',
          'ZERO_VARIANCE',
          'INSUFFICIENT_BASELINE',
          'INVALID_STATISTICS'
        ),
        observation_count,
        0
      )
    ) AS obs_insufficient,
    SUM(IF(protocol_state = 'SEVERE_ELEVATION', observation_count, 0)) AS obs_severe,
    -- TD-188 (v7): an onset is an elevation from a flat baseline.
    -- TD-189 (v8): SEVERE_ELEVATION rows count too ("elevated or worse").
    -- ISOLATED_SIGNAL is in none of these buckets.
    SUM(IF(is_escalated, observation_count, 0)) AS obs_elevated,
    SUM(IF(protocol_state = 'BELOW_BASELINE', observation_count, 0)) AS obs_below_baseline,
    SUM(IF(protocol_state = 'NO_BLOCKING_STATE_MEASURABLE', observation_count, 0))
      AS obs_not_measurable,
    SUM(IF(confidence_level = 'HIGH', observation_count, 0)) AS obs_conf_high,
    SUM(IF(confidence_level = 'MEDIUM', observation_count, 0)) AS obs_conf_medium,
    SUM(IF(regime_confidence IS NOT NULL, regime_confidence * observation_count, 0))
      AS regime_confidence_weighted_sum,
    SUM(IF(regime_confidence IS NOT NULL, observation_count, 0)) AS regime_confidence_obs,
    -- TD-189 (v8): network counts and the escalated cells' own evidence.
    COUNT(DISTINCT IF(is_escalated, asn, NULL)) AS escalated_networks,
    COUNT(DISTINCT IF(
      protocol_state NOT IN (
        'INSUFFICIENT_BASELINE',
        'LOW_SAMPLE',
        'NO_BLOCKING_STATE_MEASURABLE'
      ),
      asn,
      NULL
    )) AS measured_networks,
    SUM(IF(is_escalated, observation_count, 0)) AS obs_escalated,
    SUM(IF(is_escalated AND confidence_level = 'HIGH', observation_count, 0))
      AS obs_escalated_conf_high,
    SUM(IF(is_escalated AND confidence_level = 'MEDIUM', observation_count, 0))
      AS obs_escalated_conf_medium,
    SUM(IF(is_escalated AND regime_confidence IS NOT NULL, regime_confidence * observation_count, 0))
      AS escalated_regime_confidence_weighted_sum,
    SUM(IF(is_escalated AND regime_confidence IS NOT NULL, observation_count, 0))
      AS escalated_regime_confidence_obs,
    MAX(IF(is_escalated, protocol_stress_score, NULL)) AS escalated_stress_max,
    -- Stress for a day that is not escalated or single-network. MAX ignores
    -- NULL stress; ISOLATED_SIGNAL's fixed 40 is left out, and so (v9) are
    -- escalated cells, whose family share stayed below the threshold.
    MAX(IF(
      protocol_state != 'ISOLATED_SIGNAL' AND NOT is_escalated,
      protocol_stress_score,
      NULL
    )) AS stress_max_non_escalated,
    ANY_VALUE(intelligence_version) AS intelligence_version
  FROM regime_cell
  GROUP BY measurement_date, protocol, test_family
),

regime_family AS (
  SELECT
    a.measurement_date,
    a.protocol,
    a.test_family,
    a.obs_total,
    a.escalated_networks,
    a.measured_networks,
    a.escalated_stress_max,
    a.stress_max_non_escalated,
    a.intelligence_version,
    SAFE_DIVIDE(
      a.escalated_regime_confidence_weighted_sum,
      NULLIF(a.escalated_regime_confidence_obs, 0)
    ) AS escalated_regime_confidence,
    CASE
      WHEN SAFE_DIVIDE(a.obs_escalated_conf_high, NULLIF(a.obs_escalated, 0))
           >= t.escalated_confidence_obs_share_min
        THEN 'HIGH'
      WHEN SAFE_DIVIDE(
        a.obs_escalated_conf_high + a.obs_escalated_conf_medium,
        NULLIF(a.obs_escalated, 0)
      ) >= t.escalated_confidence_obs_share_min
        THEN 'MEDIUM'
      ELSE 'LOW'
    END AS escalated_confidence_level,
    SAFE_DIVIDE(a.obs_insufficient, NULLIF(a.obs_total, 0)) AS insufficient_share,
    SAFE_DIVIDE(a.obs_severe, NULLIF(a.obs_total, 0)) AS severe_share,
    SAFE_DIVIDE(a.obs_elevated, NULLIF(a.obs_total, 0)) AS elevated_share,
    SAFE_DIVIDE(a.obs_below_baseline, NULLIF(a.obs_total, 0)) AS below_baseline_share,
    SAFE_DIVIDE(a.obs_not_measurable, NULLIF(a.obs_total, 0)) AS not_measurable_share,
    SAFE_DIVIDE(
      a.regime_confidence_weighted_sum,
      NULLIF(a.regime_confidence_obs, 0)
    ) AS family_regime_confidence,
    CASE
      WHEN SAFE_DIVIDE(a.obs_conf_high, NULLIF(a.obs_total, 0)) >= t.high_confidence_obs_share_min
        THEN 'HIGH'
      WHEN SAFE_DIVIDE(
        a.obs_conf_high + a.obs_conf_medium,
        NULLIF(a.obs_total, 0)
      ) >= t.medium_confidence_obs_share_min
        THEN 'MEDIUM'
      ELSE 'LOW'
    END AS family_confidence_level
  FROM regime_family_agg AS a
  CROSS JOIN rollup_thresholds AS t
),

-- One struct per family, so the daily rollup can carry the chosen
-- family's evidence whole.
regime_family_packed AS (
  SELECT
    f.*,
    STRUCT(
      f.test_family,
      f.family_confidence_level,
      f.family_regime_confidence,
      f.escalated_networks,
      f.measured_networks,
      f.escalated_stress_max,
      f.stress_max_non_escalated,
      f.escalated_confidence_level,
      f.escalated_regime_confidence
    ) AS fam
  FROM regime_family AS f
),

-- Roll families up to date x protocol. Severity states are ANY-quantified
-- (some family crossed its own threshold); INSUFFICIENT_DATA is
-- ALL-quantified (every family majority-insufficient). The emitted share
-- columns keep the invariant `share >= threshold <=> state fires`:
-- MAX for severe/elevated/below, MIN for insufficient.
regime_daily_agg AS (
  SELECT
    measurement_date,
    protocol,
    MAX(severe_share) AS severe_obs_share,
    MAX(elevated_share) AS elevated_obs_share,
    MAX(below_baseline_share) AS below_baseline_share_max,
    MIN(insufficient_share) AS insufficient_obs_share,
    -- TD-188 (v7): 1 only when every family is wholly not measurable.
    MIN(not_measurable_share) AS not_measurable_share_min,
    ARRAY_AGG(fam ORDER BY severe_share DESC, obs_total DESC LIMIT 1)[OFFSET(0)] AS by_severe,
    ARRAY_AGG(fam ORDER BY elevated_share DESC, obs_total DESC LIMIT 1)[OFFSET(0)] AS by_elevated,
    ARRAY_AGG(fam ORDER BY below_baseline_share DESC, obs_total DESC LIMIT 1)[OFFSET(0)] AS by_below,
    ARRAY_AGG(fam ORDER BY obs_total DESC LIMIT 1)[OFFSET(0)] AS by_volume,
    ANY_VALUE(intelligence_version) AS intelligence_version
  FROM regime_family_packed
  GROUP BY measurement_date, protocol
),

-- The state the shares give (as in v7) and the family that drives it.
regime_daily_shares AS (
  SELECT
    a.measurement_date,
    a.protocol,
    a.insufficient_obs_share,
    a.severe_obs_share,
    a.elevated_obs_share,
    a.intelligence_version,
    CASE
      WHEN a.not_measurable_share_min >= 1.0
        THEN 'NO_BLOCKING_STATE_MEASURABLE'
      WHEN a.severe_obs_share >= t.severe_obs_share_min
        THEN 'SEVERE_ELEVATION'
      WHEN a.elevated_obs_share >= t.elevated_obs_share_min
        THEN 'ELEVATED'
      WHEN a.insufficient_obs_share >= t.insufficient_obs_share_min
        THEN 'INSUFFICIENT_DATA'
      WHEN a.below_baseline_share_max >= t.elevated_obs_share_min
        THEN 'BELOW_BASELINE'
      ELSE 'NORMAL_RANGE'
    END AS share_state,
    CASE
      WHEN a.not_measurable_share_min >= 1.0
        THEN a.by_volume
      WHEN a.severe_obs_share >= t.severe_obs_share_min
        THEN a.by_severe
      WHEN a.elevated_obs_share >= t.elevated_obs_share_min
        THEN a.by_elevated
      WHEN a.insufficient_obs_share >= t.insufficient_obs_share_min
        THEN a.by_volume
      WHEN a.below_baseline_share_max >= t.elevated_obs_share_min
        THEN a.by_below
      ELSE a.by_volume
    END AS driving
  FROM regime_daily_agg AS a
  CROSS JOIN rollup_thresholds AS t
),

regime_daily AS (
  SELECT
    s.measurement_date,
    s.protocol,
    s.insufficient_obs_share,
    s.severe_obs_share,
    s.elevated_obs_share,
    s.intelligence_version,
    -- TD-189 (v8): split by the number of escalated networks in the
    -- driving family. 0 cannot occur on an escalated day (the driving
    -- family has escalated rows); the custom check
    -- escalated_days_have_an_escalated_network fails the run if it does.
    CASE
      WHEN s.share_state IN ('SEVERE_ELEVATION', 'ELEVATED')
           AND s.driving.escalated_networks >= t.min_escalated_networks
        THEN s.share_state
      WHEN s.share_state IN ('SEVERE_ELEVATION', 'ELEVATED')
           AND s.driving.escalated_networks = 1
        THEN 'SINGLE_NETWORK_ANOMALY'
      ELSE s.share_state
    END AS protocol_state,
    CASE s.share_state
      WHEN 'SEVERE_ELEVATION' THEN 'SEVERE'
      WHEN 'ELEVATED' THEN 'ELEVATED'
    END AS escalation_level,
    s.driving.test_family AS state_driving_family,
    s.driving.escalated_networks,
    s.driving.measured_networks,
    -- Stress from the cells that set the state.
    CASE
      WHEN s.share_state IN ('SEVERE_ELEVATION', 'ELEVATED')
        THEN s.driving.escalated_stress_max
      ELSE s.driving.stress_max_non_escalated
    END AS protocol_stress_score,
    CASE
      WHEN s.share_state = 'NO_BLOCKING_STATE_MEASURABLE'
        THEN 'NOT_APPLICABLE'
      WHEN s.share_state IN ('SEVERE_ELEVATION', 'ELEVATED')
        THEN s.driving.escalated_confidence_level
      WHEN s.share_state = 'INSUFFICIENT_DATA'
        THEN 'LOW'
      ELSE s.driving.family_confidence_level
    END AS confidence_level,
    CASE
      WHEN s.share_state = 'NO_BLOCKING_STATE_MEASURABLE'
        THEN CAST(NULL AS FLOAT64)
      WHEN s.share_state IN ('SEVERE_ELEVATION', 'ELEVATED')
        THEN s.driving.escalated_regime_confidence
      ELSE s.driving.family_regime_confidence
    END AS regime_confidence
  FROM regime_daily_shares AS s
  CROSS JOIN rollup_thresholds AS t
)

SELECT
  d.date_key,
  f.protocol,
  f.measurement_volume,
  f.observation_volume,
  f.signal_rate,
  f.confidence_weighted_interference,
  f.protocol_failure_distribution,
  f.anomaly_score,
  f.rolling_baseline,
  f.anomaly_delta,
  r.protocol_stress_score,
  r.protocol_state,
  r.escalation_level,
  r.state_driving_family,
  r.escalated_networks,
  r.measured_networks,
  r.confidence_level,
  r.regime_confidence,
  r.insufficient_obs_share,
  r.severe_obs_share,
  r.elevated_obs_share,
  f.sample_quality_score,
  f.low_sample_feature_rows,
  f.sparse_window_feature_rows,
  f.zero_variance_feature_rows,
  CASE
    WHEN r.protocol_state = 'NO_BLOCKING_STATE_MEASURABLE' THEN 'NOT_MEASURABLE'
    WHEN r.protocol_state = 'SEVERE_ELEVATION' THEN 'CRITICAL_PROTOCOL_SHIFT'
    WHEN r.protocol_state = 'ELEVATED' THEN 'HIGH_PROTOCOL_ANOMALY'
    WHEN r.protocol_state = 'SINGLE_NETWORK_ANOMALY' THEN 'SINGLE_NETWORK_ANOMALY'
    WHEN r.protocol_state = 'INSUFFICIENT_DATA' THEN 'INSUFFICIENT_DATA'
    WHEN r.protocol_state = 'BELOW_BASELINE' THEN 'BELOW_BASELINE'
    ELSE 'NORMAL'
  END AS trend_state,
  'protocol_interference_trends_mart_v9' AS reporting_version,
  f.feature_version,
  r.intelligence_version,
  CURRENT_TIMESTAMP() AS snapshot_at
FROM `{{ var.project_id }}.marts.dim_dates` AS d
LEFT JOIN feature_daily AS f
  ON d.date_key = f.measurement_date
LEFT JOIN regime_daily AS r
  ON f.measurement_date = r.measurement_date
  AND f.protocol = r.protocol
WHERE f.protocol IS NOT NULL
ORDER BY d.date_key, f.protocol;