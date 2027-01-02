/* @bruin
tags:
  - reporting

name: reporting.asn_behavior_profile_mart
type: bq.sql
connection: bigquery-default

description: |
  Measurement profile for each ASN in the configured country, from
  OONI-derived features. One row per ASN over the full history (a lifetime
  snapshot, not a time series).

  v8 (TD-189, 2026-12-20, ADR-0020): the network's figure is its
  blocking-signal rate, blocking signals per 1,000 observations from probes
  on the network:
    1000 x SUM(blocking_signal_events) / SUM(observation_count)
  over the ASN's non-TCP rows in features.protocol_daily_signals, pooled
  across protocols and test families. TCP is left out because it has no
  blocking state measurable. The same formula over every non-TCP row for
  the country, all ASNs together, gives the country rate
  (kenya_blocking_signal_rate_per_1000, the same on every row);
  rate_vs_kenya is the ASN rate divided by it.

  score_band: INSUFFICIENT_EVIDENCE when the ASN has fewer than 30 observed
  non-TCP days (distinct dates with a non-TCP row whose observation_count is
  above 0) or fewer than 1,000 non-TCP observations; otherwise HIGH at 5 or
  more times the country rate, ELEVATED at 2 or more, MODERATE at 1 or more,
  else LOW. These thresholds and minimums were fixed before the rates were
  computed. They describe measurements, not what any network operator did.

  v8 removes behavioral_priority_score and behavioral_class (a score built
  from the ASN's mean weighted blocking scaled by the highest ASN, the
  natural log of its blocked-event count, an evidence-maturity multiplier, a
  per-ASN sensitivity prior from marts.dim_asn and a coupling term), and
  normalized_weighted_signal, maturity_adjusted_signal,
  censorship_sensitivity_score, censorship_intensity_tier and
  summary_insight. No prior from marts.dim_asn and no coupling count is
  used. display_asn and network_class are never NULL.

  v9 (TD-190, 2026-12-24): adds figures on app requests, the HTTP requests
  of the telegram, whatsapp and signal tests
  (marts.fact_ooni_censorship_signals): how many failed without being
  counted as a blocking signal, that share for the network and for the
  whole country, and the network's worst week for one app. The rate, its
  bands and every v8 column are unchanged.

  v10 (TD-192, 2026-12-31): splits blocking_signals_non_tcp into the
  signals from OONI's test of DNS resolvers (dnscheck, the only test in the
  test family 'dns') and those from all other families, and adds the
  country's dnscheck signals and all its non-TCP signals. The rate, its
  bands and every v9 column are unchanged.

depends:
  - marts.fact_ooni_censorship_signals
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
    description: Unweighted mean over the ASN's protocol x test_family x day rows of confidence_weighted_interference, between 0 and 1. A row with 1 observation counts the same as a row with thousands. Not used in score_band.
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
  - name: evidence_maturity_score
    type: float
    description: observation_days divided by 90, capped at 1. Reaches 1 at 90 observed days. Descriptive only; not used in score_band.
  - name: observations_non_tcp
    type: integer
    description: Sum of observation_count over the ASN's non-TCP rows in features.protocol_daily_signals. 0 when the ASN has no non-TCP rows.
  - name: blocking_signals_non_tcp
    type: integer
    description: Sum of blocking_signal_events over the ASN's non-TCP rows. 0 when the ASN has no non-TCP rows.
  - name: blocking_signals_dnscheck
    type: integer
    description: The part of blocking_signals_non_tcp from rows with test_family 'dns', that is OONI's dnscheck, a test of DNS resolvers and not of an app. 0 when there are none.
  - name: blocking_signals_app_tests
    type: integer
    description: The rest of blocking_signals_non_tcp, from every other test family (the app tests). blocking_signals_dnscheck plus this column is blocking_signals_non_tcp. 0 when there are none.
  - name: observed_days_non_tcp
    type: integer
    description: Distinct measurement dates with a non-TCP row whose observation_count is above 0. 0 when there are none.
  - name: blocking_signal_rate_per_1000
    type: float
    description: 1000 x blocking_signals_non_tcp / observations_non_tcp, pooled across protocols (TCP excluded) and test families. NULL only when observations_non_tcp is 0.
  - name: kenya_blocking_signal_rate_per_1000
    type: float
    description: The same rate over every non-TCP row for the configured country, all ASNs together. The same value on every row.
    checks:
      - name: not_null
  - name: country_blocking_signals_dnscheck
    type: integer
    description: Blocking signals from dnscheck (test_family 'dns') over every non-TCP row for the configured country, all ASNs together. The same value on every row.
    checks:
      - name: not_null
  - name: country_blocking_signals_non_tcp
    type: integer
    description: Blocking signals over every non-TCP row for the configured country, all ASNs and test families together; the numerator of kenya_blocking_signal_rate_per_1000. The same value on every row.
    checks:
      - name: not_null
  - name: rate_vs_kenya
    type: float
    description: blocking_signal_rate_per_1000 divided by kenya_blocking_signal_rate_per_1000.
  - name: evidence_sufficient
    type: boolean
    description: TRUE when observed_days_non_tcp is at least 30 and observations_non_tcp at least 1,000.
    checks:
      - name: not_null
  - name: score_band
    type: string
    description: INSUFFICIENT_EVIDENCE when evidence_sufficient is FALSE; otherwise HIGH when rate_vs_kenya is 5 or more, ELEVATED at 2 or more, MODERATE at 1 or more, else LOW. The thresholds and minimums were fixed before the rates were computed (ADR-0020).
    checks:
      - name: not_null
  - name: display_asn
    type: string
    description: ASN as recorded in marts.dim_asn ('AS' followed by the number). When the ASN has no entry there, 'AS' followed by the number, or 'Unknown ASN' when asn is 'unknown'. Never NULL.
  - name: network_class
    type: string
    description: Network classification from marts.dim_asn (for example MAJOR_KENYA_PROVIDER); 'UNCLASSIFIED' when the ASN has no entry there. Never NULL.
  - name: is_kenya_observability_core
    type: boolean
    description: Flag from marts.dim_asn marking ASNs in the core observability set. NULL when the ASN has no entry in that dimension.
  - name: dominant_protocol
    type: string
    description: |
      The protocol with the highest mean signal_rate on this ASN (a mean over
      its protocol x test_family x day rows), ties broken by protocol name
      (alphabetical). Not the protocol most often anomalous. NULL when no
      protocol on the ASN ever showed a signal (maximum mean signal_rate 0 or
      NULL); the dashboard shows "None (no signal observed)" (TD-166).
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
    description: Despite the name, a count of rows (protocol x test_family x day), not days, on this ASN in intelligence.protocol_relationships whose intelligence_state is COUPLED_PROTOCOL_ESCALATION; 0 when none. Not displayed and not used in score_band (ADR-0020).
  - name: isolated_escalation_days
    type: integer
    description: Despite the name, a count of rows (protocol x test_family x day), not days, on this ASN in intelligence.protocol_relationships whose intelligence_state is ISOLATED_PROTOCOL_ESCALATION; 0 when none. Not displayed (ADR-0020).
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
  - name: data_reliability_score
    type: float
    description: 0.60 times coverage_ratio plus 0.40 times avg_sample_quality_score (NULLs count as 0), rounded to 4 decimals, between 0 and 1.
  - name: app_requests
    type: integer
    description: HTTP requests made by the telegram, whatsapp and signal tests from probes on this network, over the full history (rows of marts.fact_ooni_censorship_signals with protocol 'http'). HTTP only, because a failed connection usually shows up again as a failed HTTP request, and counting both would count one failure twice. 0 when there are none.
  - name: app_requests_failed_not_counted
    type: integer
    description: App requests (see app_requests) that failed and are not counted as blocking signals, that is, result_state is not 'OK' and is_blocking_signal is not TRUE. They add nothing to blocking_signal_rate_per_1000. 0 when there are none.
  - name: app_requests_failed_share
    type: float
    description: app_requests_failed_not_counted divided by app_requests, between 0 and 1. NULL when there are no app requests.
  - name: country_app_requests_failed_share
    type: float
    description: The same share over all networks in the configured country together, this one included. The same value on every row.
  - name: worst_week_app
    type: string
    description: Test name (telegram, whatsapp or signal) of the network's worst week. Over weeks of one app, starting on Saturday, with at least 20 distinct measurement_id, it is the week with the highest share of app requests that failed and were not counted; ties go to more requests, then the earlier week, then app name. That share can be 0. NULL when no week qualifies.
  - name: worst_week_start_date
    type: date
    description: The Saturday that starts the worst week, DATE_TRUNC(measurement_date, WEEK(SATURDAY)). NULL when no week qualifies.
  - name: worst_week_requests
    type: integer
    description: App requests of worst_week_app in the worst week. NULL when no week qualifies.
  - name: worst_week_failed_not_counted
    type: integer
    description: Of worst_week_requests, those that failed and were not counted as blocking signals. NULL when no week qualifies.
  - name: reporting_version
    type: string
    description: Version label of this mart's logic, 'asn_behavior_profile_mart_v10'.
  - name: snapshot_at
    type: timestamp
    description: Time this table was built (UTC).

custom_checks:
  - name: display_fields_and_band_valid
    description: TD-189 (P1C-024). display_asn and network_class are never NULL, and score_band is one of HIGH, ELEVATED, MODERATE, LOW, INSUFFICIENT_EVIDENCE. Must stay 0.
    query: |
      SELECT COUNTIF(
        display_asn IS NULL
        OR network_class IS NULL
        OR score_band IS NULL
        OR score_band NOT IN ('HIGH', 'ELEVATED', 'MODERATE', 'LOW', 'INSUFFICIENT_EVIDENCE')
      )
      FROM `{{ var.project_id }}.reporting.asn_behavior_profile_mart`
    value: 0
  - name: app_request_figures_consistent
    description: TD-190. A failed, not counted count is never above its request count, and the four worst_week columns are either all NULL or all set. Must stay 0.
    query: |
      SELECT COUNTIF(
        app_requests_failed_not_counted > app_requests
        OR worst_week_failed_not_counted > worst_week_requests
        OR NOT (
          (worst_week_app IS NULL
            AND worst_week_start_date IS NULL
            AND worst_week_requests IS NULL
            AND worst_week_failed_not_counted IS NULL)
          OR (worst_week_app IS NOT NULL
            AND worst_week_start_date IS NOT NULL
            AND worst_week_requests IS NOT NULL
            AND worst_week_failed_not_counted IS NOT NULL)
        )
      )
      FROM `{{ var.project_id }}.reporting.asn_behavior_profile_mart`
    value: 0
  - name: blocking_signal_parts_add_up
    description: TD-192. On every row the dnscheck signals and the app-test signals add up to blocking_signals_non_tcp. Must stay 0.
    query: |
      SELECT COUNTIF(
        (blocking_signals_dnscheck + blocking_signals_app_tests)
          IS DISTINCT FROM blocking_signals_non_tcp
      )
      FROM `{{ var.project_id }}.reporting.asn_behavior_profile_mart`
    value: 0
  - name: observations_match_daily_signals_by_network
    description: TD-194. Counts the networks that are only here or only in features.protocol_daily_signals, or whose observation_count doesn't add up to that table's; 1 when both are empty. Must stay 0.
    query: |
      WITH here AS (
        SELECT IFNULL(asn, 'none') AS asn, SUM(observation_count) AS n
        FROM `{{ var.project_id }}.reporting.asn_behavior_profile_mart`
        GROUP BY 1
      ),
      source AS (
        SELECT IFNULL(asn, 'none') AS asn, SUM(observation_count) AS n
        FROM `{{ var.project_id }}.features.protocol_daily_signals`
        WHERE country = '{{ var.iso2 }}'
        GROUP BY 1
      )
      SELECT COUNTIF(here.n IS NULL OR here.n IS DISTINCT FROM source.n) + IF(COUNT(*) = 0, 1, 0)
      FROM here
      FULL OUTER JOIN source USING (asn)
    value: 0
@bruin */


-- TD-189 (v8, ADR-0020): every value in this CTE was fixed before any
-- rate was computed. Do not tune them to the results.
WITH rate_band_thresholds AS (

    SELECT
        -- Fixed before the values were computed: HIGH at 5 or more times
        -- the country rate.
        5.0 AS high_rate_vs_kenya_min,
        -- Fixed before the values were computed: ELEVATED at 2 or more.
        2.0 AS elevated_rate_vs_kenya_min,
        -- Fixed before the values were computed: MODERATE at 1 or more.
        1.0 AS moderate_rate_vs_kenya_min,
        -- Fixed before the values were computed: fewer observed non-TCP
        -- days than this is INSUFFICIENT_EVIDENCE.
        30 AS min_observed_days_non_tcp,
        -- Fixed before the values were computed: fewer non-TCP
        -- observations than this is INSUFFICIENT_EVIDENCE.
        1000 AS min_observations_non_tcp,
        -- TD-190. Fixed before the values were computed: a week of one app
        -- needs at least this many tests (distinct measurement_id) to be
        -- chosen as a network's worst week.
        20 AS min_tests_per_app_week
),


observation_horizon AS (

    SELECT
        COUNT(DISTINCT measurement_date)
            AS expected_observation_days

    FROM `{{ var.project_id }}.features.protocol_daily_signals`

    WHERE country = '{{ var.iso2 }}'
),


-- TD-189 (v8): the ASN's blocking-signal evidence, TCP excluded (TCP has
-- no blocking state measurable).
asn_rate_evidence AS (

    SELECT
        asn,

        SUM(observation_count)
            AS observations_non_tcp,

        SUM(blocking_signal_events)
            AS blocking_signals_non_tcp,

        -- TD-192 (v10): dnscheck is the only test in the family 'dns'
        -- (features.protocol_daily_signals); the other branch takes every
        -- other row, so the two always add up to the line above.
        SUM(IF(test_family = 'dns', blocking_signal_events, 0))
            AS blocking_signals_dnscheck,

        SUM(IF(test_family = 'dns', 0, blocking_signal_events))
            AS blocking_signals_app_tests,

        COUNT(DISTINCT IF(observation_count > 0, measurement_date, NULL))
            AS observed_days_non_tcp

    FROM `{{ var.project_id }}.features.protocol_daily_signals`

    WHERE country = '{{ var.iso2 }}'
        AND protocol != 'tcp'

    GROUP BY asn
),


-- TD-189 (v8): the same rate over every non-TCP row for the country.
country_rate AS (

    SELECT
        1000 * SAFE_DIVIDE(
            SUM(blocking_signal_events),
            SUM(observation_count)
        ) AS kenya_blocking_signal_rate_per_1000,

        -- TD-192 (v10).
        SUM(IF(test_family = 'dns', blocking_signal_events, 0))
            AS country_blocking_signals_dnscheck,

        SUM(blocking_signal_events)
            AS country_blocking_signals_non_tcp

    FROM `{{ var.project_id }}.features.protocol_daily_signals`

    WHERE country = '{{ var.iso2 }}'
        AND protocol != 'tcp'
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

        -- Row counts (protocol x test_family x day), not displayed and not
        -- used in score_band (ADR-0020).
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


-- TD-190 (v9): the app tests' HTTP requests by network, app and week. HTTP
-- only: a failed connection usually shows up again as a failed HTTP
-- request, and counting both would count one failure twice. "Failed, not
-- counted" is a result other than OK that is not a blocking signal. A week
-- starts on Saturday, as in features.ooni_weekly_signals.
app_weeks AS (

    SELECT
        COALESCE(CAST(probe_asn AS STRING), 'unknown')
            AS asn,

        test_name,

        DATE_TRUNC(measurement_date, WEEK(SATURDAY))
            AS week_start_date,

        COUNT(DISTINCT measurement_id)
            AS tests,

        COUNT(*)
            AS requests,

        COUNTIF(
            result_state != 'OK'
            AND is_blocking_signal IS NOT TRUE
        ) AS failed_not_counted

    FROM `{{ var.project_id }}.marts.fact_ooni_censorship_signals`

    WHERE country = '{{ var.iso2 }}'
        AND protocol = 'http'
        AND test_name IN ('telegram', 'whatsapp', 'signal')

    GROUP BY asn, test_name, week_start_date
),


app_totals AS (

    SELECT
        asn,

        SUM(requests)
            AS app_requests,

        SUM(failed_not_counted)
            AS app_requests_failed_not_counted

    FROM app_weeks

    GROUP BY asn
),


-- TD-190 (v9): the same share over all networks together.
country_app_share AS (

    SELECT
        SAFE_DIVIDE(
            SUM(failed_not_counted),
            SUM(requests)
        ) AS country_app_requests_failed_share

    FROM app_weeks
),


-- TD-190 (v9): per network, the app week with the highest share of requests
-- that failed and were not counted, among weeks with enough tests.
worst_week AS (

    SELECT
        w.asn,
        w.test_name AS worst_week_app,
        w.week_start_date AS worst_week_start_date,
        w.requests AS worst_week_requests,
        w.failed_not_counted AS worst_week_failed_not_counted

    FROM app_weeks w
    CROSS JOIN rate_band_thresholds t

    WHERE w.tests >= t.min_tests_per_app_week

    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY w.asn
        ORDER BY
            SAFE_DIVIDE(w.failed_not_counted, w.requests) DESC,
            w.requests DESC,
            w.week_start_date ASC,
            w.test_name ASC
    ) = 1
),


scaled_features AS (

    SELECT
        f.*,
        h.expected_observation_days,

        SAFE_DIVIDE(
            f.observation_days,
            h.expected_observation_days
        ) AS coverage_ratio,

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


rated AS (

    SELECT
        s.*,

        COALESCE(e.observations_non_tcp, 0)
            AS observations_non_tcp,

        COALESCE(e.blocking_signals_non_tcp, 0)
            AS blocking_signals_non_tcp,

        COALESCE(e.blocking_signals_dnscheck, 0)
            AS blocking_signals_dnscheck,

        COALESCE(e.blocking_signals_app_tests, 0)
            AS blocking_signals_app_tests,

        COALESCE(e.observed_days_non_tcp, 0)
            AS observed_days_non_tcp,

        -- NULL when the ASN has no non-TCP observations.
        1000 * SAFE_DIVIDE(
            e.blocking_signals_non_tcp,
            e.observations_non_tcp
        ) AS blocking_signal_rate_per_1000,

        c.kenya_blocking_signal_rate_per_1000,

        c.country_blocking_signals_dnscheck,

        c.country_blocking_signals_non_tcp

    FROM scaled_features s

    LEFT JOIN asn_rate_evidence e
        ON s.asn = e.asn

    CROSS JOIN country_rate c
),


banded AS (

    SELECT
        r.*,

        SAFE_DIVIDE(
            r.blocking_signal_rate_per_1000,
            r.kenya_blocking_signal_rate_per_1000
        ) AS rate_vs_kenya,

        (
            r.observed_days_non_tcp >= t.min_observed_days_non_tcp
            AND r.observations_non_tcp >= t.min_observations_non_tcp
        ) AS evidence_sufficient

    FROM rated r
    CROSS JOIN rate_band_thresholds t
),


final_scores AS (

    SELECT
        b.*,

        CASE
            WHEN NOT b.evidence_sufficient
                THEN 'INSUFFICIENT_EVIDENCE'
            WHEN b.rate_vs_kenya >= t.high_rate_vs_kenya_min
                THEN 'HIGH'
            WHEN b.rate_vs_kenya >= t.elevated_rate_vs_kenya_min
                THEN 'ELEVATED'
            WHEN b.rate_vs_kenya >= t.moderate_rate_vs_kenya_min
                THEN 'MODERATE'
            ELSE 'LOW'
        END AS score_band,

        -- TD-189 (P1C-024): never NULL, so the page's contract does not
        -- drop an ASN that marts.dim_asn lacks.
        COALESCE(
            d.asn,
            IF(b.asn = 'unknown', 'Unknown ASN', CONCAT('AS', b.asn))
        ) AS display_asn,

        COALESCE(d.network_class, 'UNCLASSIFIED')
            AS network_class,

        d.is_kenya_observability_core,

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
                (
                    COALESCE(
                        b.coverage_ratio,
                        0
                    ) * 0.60
                )
                +
                (
                    COALESCE(
                        b.avg_sample_quality_score,
                        0
                    ) * 0.40
                )
            ),
            4
        ) AS data_reliability_score,

        -- TD-190 (v9): shown beside the rate; none of these enters it.
        COALESCE(ar.app_requests, 0)
            AS app_requests,

        COALESCE(ar.app_requests_failed_not_counted, 0)
            AS app_requests_failed_not_counted,

        -- NULL when the ASN has no app requests.
        SAFE_DIVIDE(
            ar.app_requests_failed_not_counted,
            ar.app_requests
        ) AS app_requests_failed_share,

        cs.country_app_requests_failed_share,

        ww.worst_week_app,
        ww.worst_week_start_date,
        ww.worst_week_requests,
        ww.worst_week_failed_not_counted

    FROM banded b

    CROSS JOIN rate_band_thresholds t

    CROSS JOIN country_app_share cs

    LEFT JOIN app_totals ar
        ON b.asn = ar.asn

    LEFT JOIN worst_week ww
        ON b.asn = ww.asn

    LEFT JOIN `{{ var.project_id }}.marts.dim_asn` d
        ON CAST(b.asn AS STRING)
        = CAST(d.asn_numeric AS STRING)

    LEFT JOIN dominant_protocol dp
        ON b.asn = dp.asn

    LEFT JOIN protocol_metrics pm
        ON b.asn = pm.asn

    LEFT JOIN intelligence_metrics i
        ON b.asn = i.asn
)


SELECT
    fs.*,

    'asn_behavior_profile_mart_v10'
        AS reporting_version,

    CURRENT_TIMESTAMP()
        AS snapshot_at

FROM final_scores fs

ORDER BY
    evidence_sufficient DESC,
    blocking_signal_rate_per_1000 DESC,
    asn
