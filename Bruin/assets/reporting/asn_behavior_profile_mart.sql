/* @bruin
tags:
  - reporting

name: reporting.asn_behavior_profile_mart
type: bq.sql
connection: bigquery-default

description: |
  Behavioral observability profile for Kenyan ASNs using normalized
  OONI-derived feature and intelligence distributions.

depends:
  - features.protocol_daily_signals
  - features.validate_protocol_daily_signals
  - intelligence.protocol_relationships
  - intelligence.validate_ooni_intelligence_contracts
  - marts.dim_asn

materialization:
  type: table
  strategy: create+replace

columns:
  - name: asn
    type: string
    description: Autonomous system number as text, or 'unknown'. The table's grain is one row per ASN for the configured country, over the full history in features.protocol_daily_signals (a lifetime snapshot, not a time series).
    checks:
      - name: not_null
      - name: unique
  - name: observation_days
    type: integer
    description: Distinct measurement dates with any observation on this ASN.
  - name: last_data_observation_date
    type: date
    description: Latest measurement_date with an observation on this ASN.
  - name: measurement_count
    type: integer
    description: Sum of the daily measurement counts across all of the ASN's days, protocols and test families. A measurement observed on several protocols is counted once per protocol.
  - name: observation_count
    type: integer
    description: Sum of the daily observation counts across all of the ASN's days, protocols and test families.
  - name: avg_blocking_rate
    type: float
    description: Mean over the ASN's daily rows of blocked_rate_observation_weighted (blocking-signal observations over observations), between 0 and 1.
  - name: avg_weighted_blocking
    type: float
    description: Mean over the ASN's daily rows of confidence_weighted_interference, between 0 and 1. The base for normalized_weighted_signal and censorship_intensity_tier.
  - name: blocking_variability
    type: float
    description: Sample standard deviation of the ASN's daily signal_rate values. NULL with fewer than two rows.
  - name: total_blocked_events
    type: integer
    description: Sum of blocked_events across all of the ASN's days, protocols and test families.
  - name: avg_sample_quality_score
    type: float
    description: Mean of the daily sample_quality_score, between 0 and 1.
  - name: low_sample_days
    type: integer
    description: Number of the ASN's daily rows flagged low_sample_flag (fewer than 5 measurements).
  - name: sparse_window_days
    type: integer
    description: Number of the ASN's daily rows flagged sparse_window_flag (fewer than 7 prior baseline days).
  - name: zero_variance_days
    type: integer
    description: Number of the ASN's daily rows flagged zero_variance_flag.
  - name: feature_version
    type: string
    description: Version label of features.protocol_daily_signals that fed this row.
  - name: expected_observation_days
    type: integer
    description: Distinct measurement dates in features.protocol_daily_signals for the configured country (all ASNs). The denominator of coverage_ratio; the same value on every row.
  - name: coverage_ratio
    type: float
    description: observation_days divided by expected_observation_days, between 0 and 1.
  - name: normalized_weighted_signal
    type: float
    description: avg_weighted_blocking divided by the highest avg_weighted_blocking across all ASNs in the table, so the top ASN is 1. NULL when that maximum is 0.
  - name: evidence_maturity_score
    type: float
    description: observation_days divided by 90, capped at 1. Reaches 1 at 90 observed days.
  - name: maturity_adjusted_signal
    type: float
    description: normalized_weighted_signal (0 if NULL) times LOG(1 + total_blocked_events) times evidence_maturity_score, rounded to 4 decimals. LOG is the natural logarithm.
  - name: display_asn
    type: string
    description: ASN as recorded in marts.dim_asn. NULL when the ASN has no entry in that dimension.
  - name: network_class
    type: string
    description: Network classification from marts.dim_asn (for example MAJOR_KENYA_PROVIDER). NULL when the ASN has no entry in that dimension.
  - name: is_kenya_observability_core
    type: boolean
    description: Flag from marts.dim_asn marking ASNs in the core observability set. NULL when the ASN has no entry in that dimension.
  - name: censorship_sensitivity_score
    type: float
    description: Sensitivity weight from marts.dim_asn, used as a multiplier in behavioral_priority_score (0.50 when NULL). NULL when the ASN has no entry in that dimension.
  - name: dominant_protocol
    type: string
    description: |
      The protocol with the highest average signal_rate on this ASN, ties
      broken by protocol name (alphabetical). NULL when no protocol on the
      ASN ever showed a signal (maximum average signal_rate 0 or NULL);
      the dashboard shows "None (no signal observed)" (TD-166).
  - name: latest_protocol
    type: string
    description: |
      The protocol of the row chosen from intelligence.protocol_relationships
      on the ASN's latest measurement_date: highest signal_rate that day,
      then protocol name, then test_family (alphabetical). NULL when that
      row's signal_rate is 0 or NULL (no signal observed that day) (TD-167).
      The other latest_* and strongest_driver_* columns come from the same
      row and are not nulled (TD-166).
  - name: primary_blocking_protocol_share
    type: float
    description: |
      The dominant protocol's blocked events divided by all of this ASN's
      blocked events across protocols, in [0, 1]. NULL when dominant_protocol
      is NULL (no signal) or the ASN has no blocked events (TD-167; before
      this it was always 1.0 or NULL).
  - name: total_active_protocols
    type: integer
    description: Number of protocols with at least one blocked event on this ASN (0 to 4).
  - name: protocol_diversity_score
    type: integer
    description: Computed identically to total_active_protocols (the number of protocols with at least one blocked event); kept as a separate column for existing consumers.
  - name: intelligence_version
    type: string
    description: Version label of intelligence.protocol_relationships that fed this row. NULL when the ASN has no rows there.
  - name: coupled_escalation_days
    type: integer
    description: Rows on this ASN in intelligence.protocol_relationships whose intelligence_state is COUPLED_PROTOCOL_ESCALATION; 0 when none.
  - name: isolated_escalation_days
    type: integer
    description: Rows on this ASN in intelligence.protocol_relationships whose intelligence_state is ISOLATED_PROTOCOL_ESCALATION; 0 when none.
  - name: max_intelligence_confidence_score
    type: float
    description: Highest final_confidence_score among the ASN's rows in intelligence.protocol_relationships.
  - name: latest_intelligence_date
    type: date
    description: Latest measurement_date with a row for this ASN in intelligence.protocol_relationships.
  - name: latest_intelligence_state
    type: string
    description: intelligence_state of the same row that latest_protocol is taken from.
  - name: latest_confidence_level
    type: string
    description: final_confidence_level of the same row that latest_protocol is taken from.
  - name: strongest_driver_protocol
    type: string
    description: strongest_driver_protocol of the same row that latest_protocol is taken from; the protocol identified as leading the escalation.
  - name: strongest_driver_lag_days
    type: integer
    description: strongest_driver_lag_days of the same row that latest_protocol is taken from; the lag in days of that driver protocol.
  - name: behavioral_priority_score
    type: float
    description: maturity_adjusted_signal times censorship_sensitivity_score (0.50 if NULL) times (1 plus 0.02 times coupled_escalation_days), rounded to 4 decimals. The input to behavioral_class.
  - name: data_reliability_score
    type: float
    description: 0.60 times coverage_ratio plus 0.40 times avg_sample_quality_score (NULLs count as 0), rounded to 4 decimals, between 0 and 1.
  - name: behavioral_class
    type: string
    description: Band of behavioral_priority_score. HIGH_SIGNAL_PROVIDER at 1.00 or more, ELEVATED_SIGNAL_PROVIDER at 0.35 or more, VARIABLE_BEHAVIOR at 0.05 or more, otherwise STABLE.
  - name: censorship_intensity_tier
    type: string
    description: Band of avg_weighted_blocking. VERY_HIGH at 0.0035 or more, HIGH at 0.0025 or more, MEDIUM at 0.0015 or more, otherwise LOW.
  - name: summary_insight
    type: string
    description: One-sentence text label chosen by fixed rules from network_class, avg_weighted_blocking, data_reliability_score, coverage_ratio and coupled_escalation_days. Not free-form analysis.
  - name: reporting_version
    type: string
    description: Version label of this mart's logic, 'asn_behavior_profile_mart_v7_1'.
  - name: snapshot_at
    type: timestamp
    description: Time this table was built (UTC).
@bruin */


WITH observation_horizon AS (

    SELECT
        COUNT(DISTINCT measurement_date)
            AS expected_observation_days

    FROM `{{ var.project_id }}.features.protocol_daily_signals`

    WHERE country = '{{ var.iso2 }}'
),


protocol_averages AS (

    SELECT
        asn,
        protocol,

        AVG(signal_rate)
            AS avg_protocol_signal_rate,

        SUM(blocked_events)
            AS protocol_blocked_events

    FROM `{{ var.project_id }}.features.protocol_daily_signals`

    WHERE country = '{{ var.iso2 }}'

    GROUP BY asn, protocol
),


dominant_protocol AS (

    SELECT
        ranked.asn,

        -- TD-166 (2026-12-02): no dominant protocol when no protocol on
        -- this ASN ever showed a signal (max average rate 0 or NULL);
        -- otherwise ties go to the alphabetically first protocol.
        IF(
            COALESCE(ranked.max_avg_protocol_signal_rate, 0) = 0,
            NULL,
            ranked.protocol
        ) AS dominant_protocol,

        -- TD-167 (2026-12-02): the share is computed in the inner subquery
        -- (blocking_share), before the protocol_rank = 1 filter, so it is
        -- the dominant protocol's blocked events over ALL of this ASN's
        -- blocked events. NULL when there is no dominant protocol, and
        -- (SAFE_DIVIDE) when the ASN has no blocked events.
        IF(
            COALESCE(ranked.max_avg_protocol_signal_rate, 0) = 0,
            NULL,
            ranked.blocking_share
        ) AS primary_blocking_protocol_share

    FROM (

        SELECT
            *,

            SAFE_DIVIDE(
                protocol_blocked_events,
                SUM(protocol_blocked_events) OVER (PARTITION BY asn)
            ) AS blocking_share,

            ROW_NUMBER() OVER (
                PARTITION BY asn
                ORDER BY avg_protocol_signal_rate DESC NULLS LAST,
                    protocol ASC
            ) AS protocol_rank,

            MAX(avg_protocol_signal_rate) OVER (
                PARTITION BY asn
            ) AS max_avg_protocol_signal_rate

        FROM protocol_averages

    ) ranked

    WHERE ranked.protocol_rank = 1
),


protocol_metrics AS (

    SELECT
        asn,

        COUNTIF(protocol_blocked_events > 0)
            AS total_active_protocols,

        COUNTIF(protocol_blocked_events > 0)
            AS protocol_diversity_score

    FROM protocol_averages

    GROUP BY asn
),


feature_metrics AS (

    SELECT
        asn,

        COUNT(DISTINCT measurement_date)
            AS observation_days,

        MAX(measurement_date)
            AS last_data_observation_date,

        SUM(measurement_count)
            AS measurement_count,

        SUM(observation_count)
            AS observation_count,

        AVG(blocked_rate_observation_weighted)
            AS avg_blocking_rate,

        AVG(confidence_weighted_interference)
            AS avg_weighted_blocking,

        STDDEV(signal_rate)
            AS blocking_variability,

        SUM(blocked_events)
            AS total_blocked_events,

        AVG(sample_quality_score)
            AS avg_sample_quality_score,

        COUNTIF(low_sample_flag)
            AS low_sample_days,

        COUNTIF(sparse_window_flag)
            AS sparse_window_days,

        COUNTIF(zero_variance_flag)
            AS zero_variance_days,

        ANY_VALUE(feature_version)
            AS feature_version

    FROM
        `{{ var.project_id }}.features.protocol_daily_signals`

    WHERE country = '{{ var.iso2 }}'

    GROUP BY asn
),


intelligence_metrics AS (

    SELECT
        asn,

        COUNTIF(
            intelligence_state =
            'COUPLED_PROTOCOL_ESCALATION'
        ) AS coupled_escalation_days,

        COUNTIF(
            intelligence_state =
            'ISOLATED_PROTOCOL_ESCALATION'
        ) AS isolated_escalation_days,

        MAX(final_confidence_score)
            AS max_intelligence_confidence_score,

        ARRAY_AGG(
            STRUCT(
                measurement_date,
                protocol,
                signal_rate,
                intelligence_state,
                final_confidence_level,
                strongest_driver_protocol,
                strongest_driver_lag_days
            )
            -- TD-166 (2026-12-02): an ASN usually has several rows on its
            -- latest date (one per protocol x test_family), so order fully:
            -- highest signal_rate that day, then protocol, then test_family
            -- (the last key makes the order total at this table's grain).
            ORDER BY
                measurement_date DESC,
                signal_rate DESC NULLS LAST,
                protocol ASC,
                test_family ASC
            LIMIT 1
        )[OFFSET(0)] AS latest_intelligence,

        ANY_VALUE(intelligence_version)
            AS intelligence_version

    FROM
        `{{ var.project_id }}.intelligence.protocol_relationships`

    WHERE country = '{{ var.iso2 }}'

    GROUP BY asn
),


scaled_features AS (

    SELECT
        f.*,
        h.expected_observation_days,

        SAFE_DIVIDE(
            f.observation_days,
            h.expected_observation_days
        ) AS coverage_ratio,

        SAFE_DIVIDE(
            f.avg_weighted_blocking,
            NULLIF(
                MAX(
                    f.avg_weighted_blocking
                ) OVER (),
                0
            )
        ) AS normalized_weighted_signal,

        LEAST(
            1.0,
            SAFE_DIVIDE(
                f.observation_days,
                90.0
            )
        ) AS evidence_maturity_score

    FROM feature_metrics f
    CROSS JOIN observation_horizon h
),


scored AS (

    SELECT
        s.*,

        ROUND(
            (
                COALESCE(
                    s.normalized_weighted_signal,
                    0
                )
                * LOG(
                    1 +
                    COALESCE(
                        s.total_blocked_events,
                        0
                    )
                )
                * s.evidence_maturity_score
            ),
            4
        ) AS maturity_adjusted_signal

    FROM scaled_features s
),


final_scores AS (

    SELECT
        s.*,

        d.asn AS display_asn,
        d.network_class,
        d.is_kenya_observability_core,
        d.censorship_sensitivity_score,

        dp.dominant_protocol,
        dp.primary_blocking_protocol_share,

        pm.total_active_protocols,
        pm.protocol_diversity_score,

        i.intelligence_version,

        COALESCE(i.coupled_escalation_days,0)
            AS coupled_escalation_days,

        COALESCE(i.isolated_escalation_days,0)
            AS isolated_escalation_days,

        i.max_intelligence_confidence_score,

        i.latest_intelligence.measurement_date
            AS latest_intelligence_date,

        -- TD-167 (2026-12-02): NULL when the chosen row shows no signal
        -- (signal_rate 0 or NULL), same rule as dominant_protocol, instead
        -- of the alphabetically first protocol of an all-zero day.
        IF(
            COALESCE(i.latest_intelligence.signal_rate, 0) = 0,
            NULL,
            i.latest_intelligence.protocol
        ) AS latest_protocol,

        i.latest_intelligence.intelligence_state
            AS latest_intelligence_state,

        i.latest_intelligence.final_confidence_level
            AS latest_confidence_level,

        i.latest_intelligence.strongest_driver_protocol,

        i.latest_intelligence.strongest_driver_lag_days,

        ROUND(
            (
                s.maturity_adjusted_signal
                * COALESCE(
                    d.censorship_sensitivity_score,
                    0.50
                )
                * (
                    1 +
                    COALESCE(
                        i.coupled_escalation_days,
                        0
                    ) * 0.02
                )
            ),
            4
        ) AS behavioral_priority_score,

        ROUND(
            (
                (
                    COALESCE(
                        s.coverage_ratio,
                        0
                    ) * 0.60
                )
                +
                (
                    COALESCE(
                        s.avg_sample_quality_score,
                        0
                    ) * 0.40
                )
            ),
            4
        ) AS data_reliability_score

    FROM scored s

    LEFT JOIN `{{ var.project_id }}.marts.dim_asn` d
        ON CAST(s.asn AS STRING)
        = CAST(d.asn_numeric AS STRING)

    LEFT JOIN dominant_protocol dp
        ON s.asn = dp.asn

    LEFT JOIN protocol_metrics pm
        ON s.asn = pm.asn

    LEFT JOIN intelligence_metrics i
        ON s.asn = i.asn
)


SELECT
    fs.*,

    CASE
        WHEN behavioral_priority_score >= 1.00 THEN 'HIGH_SIGNAL_PROVIDER'
        WHEN behavioral_priority_score >= 0.35 THEN 'ELEVATED_SIGNAL_PROVIDER'
        WHEN behavioral_priority_score >= 0.05 THEN 'VARIABLE_BEHAVIOR'
        ELSE 'STABLE'
    END AS behavioral_class,

    CASE
        WHEN avg_weighted_blocking >= 0.0035 THEN 'VERY_HIGH'
        WHEN avg_weighted_blocking >= 0.0025 THEN 'HIGH'
        WHEN avg_weighted_blocking >= 0.0015 THEN 'MEDIUM'
        ELSE 'LOW'
    END AS censorship_intensity_tier,

    CASE
        WHEN network_class='MAJOR_KENYA_PROVIDER'
            AND avg_weighted_blocking>=0.0025
            AND data_reliability_score>=0.70
        THEN 'High blocking signal on major provider with strong evidence coverage'

        WHEN avg_weighted_blocking>=0.0035
            AND coverage_ratio<0.20
        THEN 'Very high blocking intensity observed with limited evidence coverage'

        WHEN coupled_escalation_days>=10
        THEN 'Frequent multi-protocol escalation behavior detected'

        WHEN data_reliability_score<0.35
        THEN 'Observed blocking signals have low reliability and sparse coverage'

        WHEN avg_weighted_blocking>=0.0025
        THEN 'Elevated blocking activity observed across monitored protocols'

        ELSE 'Relatively stable observable network behavior'
    END AS summary_insight,

    'asn_behavior_profile_mart_v7_1'
        AS reporting_version,

    CURRENT_TIMESTAMP()
        AS snapshot_at

FROM final_scores fs

ORDER BY behavioral_priority_score DESC