/* @bruin
name: features.ooni_weekly_signals
type: bq.sql
connection: bigquery-default

tags:
  - features_bq
  - dataset_ooni
  - ooni_weekly_aggregation

description: |
  Weekly OONI signal table. A week starts on Saturday:
  week_start_date = DATE_TRUNC(measurement_date, WEEK(SATURDAY)). The
  Saturday anchor was originally chosen to line up with ACLED's weekly
  tables; those assets are archived, so the alignment is historical and
  the anchor now stands on its own. It is not the ISO (Monday) week of
  features.ooni_coverage_weekly.

  Grain: week_start_date x test_name.

  TWO INDEPENDENT SERIES, NEVER MERGED. This table carries two column
  groups -- anomalous_* (from int.ooni_measurement_verdicts, OONI's own
  per-measurement OK/CONFIRMED/ANOMALOUS/FAILED vocabulary) and blocked_*
  (from int.ooni_experiment_results, the per-observation result_state
  BLOCKED/OK/DOWN/UNKNOWN classification) -- placed side by side in one
  wide row per (week_start_date, test_name) for query convenience only.
  They are NOT commensurable and must never be averaged, blended, or
  combined into a single score: ANOMALOUS is a broader per-measurement
  signal (interference-consistent, not necessarily a confirmed block) and
  BLOCKED is a narrower per-observation, connection-level positive
  detection. This project's own methodology principle (Extension A,
  docs/07-governance/methodology-internal.md:52) requires disagreeing
  independent inference layers to be disclosed side by side, never
  silently merged -- the same non-merge discipline ADR-0009 already
  established for the LLM extraction layer.

  Verified before building (planning-stage assumptions checked, not
  trusted): (1) int.ooni_experiment_results carries a real test_name
  column (not just protocol) -- confirmed via INFORMATION_SCHEMA.COLUMNS,
  so blocked_* aggregates at test_name grain natively, no translation
  needed. This also matches the grain the existing Phase 0 golden fixture
  (tests/fixtures/ooni_weekly_golden/finance_bill_2024.json) already used.
  (2) tor drops out of both series with no explicit filter needed: it is
  always ooni_verdict IS NULL (NOT_IMPLEMENTED, per int.ooni_measurement_
  verdicts_candidate's header) and has zero live rows in int.ooni_
  experiment_results (structural -- see the Phase 0 fixture's own note).
  (3) anomalous_total_scored counts every non-NULL verdict, so NULL rows
  (tor, NOT_IMPLEMENTED; rows discarded by the probe-accuracy gate) are
  left out. Signal's ANOMALOUS rate over this denominator was 17.9% when
  the asset was built; after ADR-0017 discarded signal test_version 0.2.4
  it is about 1.0% over the whole period (362 of 35,095, checked
  2026-12-19). Figures in this header are dated, not maintained.

  DENOMINATOR (P1B2-014): anomalous_total_scored includes FAILED verdicts
  (only dnscheck and psiphon have any). This differs from scored_count in
  features.ooni_coverage_weekly (OK, ANOMALOUS or CONFIRMED only) and is
  kept as it is.

  BASELINE METHODOLOGY: unweighted trailing mean and stddev of the weekly
  rate, a sample-count gate and an effective-stddev floor, the pattern of
  features.protocol_daily_signals. The window is the 12 calendar weeks
  before the current week (v2, 2026-12-19): RANGE BETWEEN 84 PRECEDING
  AND 1 PRECEDING over UNIX_DATE(week_start_date), 84 = 12 x 7 days. v1
  used ROWS BETWEEN 12 PRECEDING AND 1 PRECEDING, 12 rows, which reached
  further back than 12 weeks for a series with missing weeks (signal has
  2 gaps, the longest 56 days). For a series with no missing weeks the
  two frames hold the same rows. 12 weeks (about a quarter) was chosen
  over reinterpreting protocol_daily_signals' 30-day window as 30 weeks
  (about 7 months); the choice originally followed ACLED's weekly
  baselines, now archived. min_baseline_weeks = 7 is the sample-count
  gate: fewer prior weeks in the window than that sets the sparse flag.
  min_measurements_per_week = 5 sets the low-sample flag; it fires on one
  row today (a signal week with 1 scored measurement, the lowest weekly
  count in the table).

  WHAT THE BASELINE CONTAINS (P1B2-013, P1B2-015): every prior week in
  the window, at full weight, including low-sample weeks and weeks inside
  a multi-week block. During a sustained block the block's own weeks
  enter the baseline, so the z-scores fall while the rate stays high
  (telegram, week of 2024-11-23: anomalous_rate 0.3947, z about 0.9).
  This logic is kept; read a falling z during a high rate as baseline
  contamination, not as the block easing.

  SAMPLE QUALITY: a coverage-only score (volume relative to a fixed
  target, LEAST-capped at 1.0), not a full replica of protocol_daily_
  signals' 3-term sample_quality_score -- that formula's third term
  (1 - unknown_rate) has no analogue for the anomalous_* series (OONI's
  OK/CONFIRMED/ANOMALOUS/FAILED vocabulary has no UNKNOWN state), so
  applying it only to blocked_* would make the two series' quality scores
  inconsistent in what they measure. Both series use coverage only.
  Targets (200 scored measurements/week, 500 observations/week) are set
  well below the observed medians (336-8,774 scored and 1,208-40,550
  observations per week, 2026-12-19)
  so the score saturates at 1.0 for the large majority of real weeks and
  only discounts genuinely thin ones.

depends:
  - int.ooni_measurement_verdicts
  - int.ooni_experiment_results

materialization:
  type: table
  strategy: create+replace

columns:
  - name: week_start_date
    type: date
    checks:
      - name: not_null
  - name: test_name
    type: string
    checks:
      - name: not_null
  - name: country
    type: string
    checks:
      - name: not_null
  - name: anomalous_total_scored
    type: integer
    description: Measurements of the test in the week with any non-NULL ooni_verdict (OK, CONFIRMED, ANOMALOUS or FAILED). Includes FAILED (only dnscheck and psiphon have any), unlike scored_count in features.ooni_coverage_weekly. Denominator of anomalous_rate.
  - name: anomalous_rate
    type: float
    description: anomalous_count / anomalous_total_scored. OONI's ANOMALOUS verdicts over all scored measurements of the test in the week, FAILED included.
  - name: anomalous_zscore_12w
    type: float
    description: (anomalous_rate - mean of the rate over the 12 calendar weeks before this one) / effective stddev. The baseline includes every prior week in the window, low-sample weeks and weeks inside a multi-week block included, so during a sustained block the z falls while the rate stays high.
  - name: anomalous_sparse_baseline_flag
    type: boolean
    description: TRUE when fewer than 7 prior weeks with an anomalous_rate fall in the 12-calendar-week window. The z-score is then not reliable.
  - name: anomalous_low_sample_flag
    type: boolean
    description: TRUE when anomalous_total_scored is below 5 (or missing). The week still enters later weeks' baselines at full weight.
  - name: blocked_total_observations
    type: integer
    description: Observations of the test in the week in int.ooni_experiment_results, across every protocol layer (DNS, TCP, TLS, HTTP), excluding zero-accuracy measurements. Denominator of blocked_rate.
  - name: blocked_rate
    type: float
    description: BLOCKED observations over all observations of the test across all protocol layers, so ordinary HTTP responses classified OK are part of the denominator. From 2026-12-16 a connection reset on a plain http:// request counts as BLOCKED, which raised blocked counts over the whole period.
  - name: blocked_zscore_12w
    type: float
    description: (blocked_rate - mean of the rate over the 12 calendar weeks before this one) / effective stddev. Same baseline caveats as anomalous_zscore_12w.
  - name: blocked_sparse_baseline_flag
    type: boolean
    description: TRUE when fewer than 7 prior weeks with a blocked_rate fall in the 12-calendar-week window.
  - name: blocked_low_sample_flag
    type: boolean
    description: TRUE when blocked_total_observations is below 5 (or missing). The week still enters later weeks' baselines at full weight.

custom_checks:
  - name: weekly_counts_match_independent_recount
    description: |
      TD-176. Recounts anomalous_total_scored, anomalous_count,
      blocked_total_observations and blocked_count straight from
      int.ooni_measurement_verdicts and int.ooni_experiment_results, then
      FULL OUTER JOINs the recount to this table on (week_start_date,
      test_name). Returns the number of rows that are on one side only or
      differ in any of the four counts. Must stay 0.
      The recount is independent by design: it re-expresses the same
      definitions without reusing this asset's CTEs. The Saturday week is
      written as DATE_SUB(d, INTERVAL MOD(EXTRACT(DAYOFWEEK FROM d), 7) DAY),
      the scored filter as an explicit list of the four OONI verdicts
      (so a new verdict value would surface as a mismatch), and the
      zero-accuracy exclusion as a conditional count.
    query: |
      WITH recount_verdicts AS (
        SELECT
          DATE_SUB(measurement_date, INTERVAL MOD(EXTRACT(DAYOFWEEK FROM measurement_date), 7) DAY) AS wk,
          test_name,
          SUM(IF(ooni_verdict IN ('OK', 'CONFIRMED', 'ANOMALOUS', 'FAILED'), 1, 0)) AS n_scored,
          SUM(IF(ooni_verdict = 'ANOMALOUS', 1, 0)) AS n_anomalous
        FROM `{{ var.project_id }}.int.ooni_measurement_verdicts`
        WHERE country = '{{ var.iso2 }}'
        GROUP BY wk, test_name
        HAVING n_scored > 0
      ),
      recount_observations AS (
        SELECT
          DATE_SUB(measurement_date, INTERVAL MOD(EXTRACT(DAYOFWEEK FROM measurement_date), 7) DAY) AS wk,
          test_name,
          SUM(IF(ooni_zero_accuracy_rule_id IS NULL, 1, 0)) AS n_obs,
          SUM(IF(ooni_zero_accuracy_rule_id IS NULL AND result_state = 'BLOCKED', 1, 0)) AS n_blocked
        FROM `{{ var.project_id }}.int.ooni_experiment_results`
        WHERE country = '{{ var.iso2 }}'
        GROUP BY wk, test_name
        HAVING n_obs > 0
      ),
      recount AS (
        SELECT
          IFNULL(rv.wk, ro.wk) AS wk,
          IFNULL(rv.test_name, ro.test_name) AS test_name,
          rv.n_scored, rv.n_anomalous, ro.n_obs, ro.n_blocked
        FROM recount_verdicts AS rv
        FULL OUTER JOIN recount_observations AS ro
          ON rv.wk = ro.wk AND rv.test_name = ro.test_name
      )
      SELECT COUNT(*)
      FROM `{{ var.project_id }}.features.ooni_weekly_signals` AS f
      FULL OUTER JOIN recount AS r
        ON f.week_start_date = r.wk AND f.test_name = r.test_name
      WHERE f.week_start_date IS NULL
        OR r.wk IS NULL
        OR f.anomalous_total_scored IS DISTINCT FROM r.n_scored
        OR f.anomalous_count IS DISTINCT FROM r.n_anomalous
        OR f.blocked_total_observations IS DISTINCT FROM r.n_obs
        OR f.blocked_count IS DISTINCT FROM r.n_blocked
    value: 0
  - name: one_row_per_week_and_test
    description: TD-194. Counts the pairs of week and test that have more than one row, or 1 when the table is empty. Must stay 0.
    query: |
      SELECT COUNTIF(n > 1) + IF(COUNT(*) = 0, 1, 0)
      FROM (
        SELECT COUNT(*) AS n
        FROM `{{ var.project_id }}.features.ooni_weekly_signals`
        GROUP BY week_start_date, test_name
      )
    value: 0
  - name: only_the_configured_country
    description: TD-194. Counts rows of any other country than the one the run is for, or 1 when the table is empty. The country here is written by this asset, not carried from the data. Must stay 0.
    query: |
      SELECT COUNTIF(country IS DISTINCT FROM '{{ var.iso2 }}') + IF(COUNT(*) = 0, 1, 0)
      FROM `{{ var.project_id }}.features.ooni_weekly_signals`
    value: 0
@bruin */

WITH thresholds AS (
  SELECT
    12 AS baseline_window_weeks,
    7 AS min_baseline_weeks,
    5 AS min_measurements_per_week,
    0.0005 AS baseline_stddev_floor,
    200.0 AS target_scored_measurements_per_week,
    500.0 AS target_observations_per_week
),

anomalous_weekly AS (
  SELECT
    DATE_TRUNC(measurement_date, WEEK(SATURDAY)) AS week_start_date,
    test_name,
    COUNT(*) AS anomalous_total_scored,
    COUNTIF(ooni_verdict = 'ANOMALOUS') AS anomalous_count
  FROM `{{ var.project_id }}.int.ooni_measurement_verdicts`
  WHERE country = '{{ var.iso2 }}'
    -- Excludes NULL (NOT_IMPLEMENTED tor + DISCARDED_BAD_PROBE_VERSION
    -- signal rows) -- see the header's denominator notes. ADR-0017
    -- (2026-11-22): also DISCARDED_OONI_ZERO_ACCURACY rows, which now
    -- include signal test_version 0.2.4. FAILED stays in (P1B2-014).
    AND ooni_verdict IS NOT NULL
  GROUP BY week_start_date, test_name
),

blocked_weekly AS (
  SELECT
    DATE_TRUNC(measurement_date, WEEK(SATURDAY)) AS week_start_date,
    test_name,
    COUNT(*) AS blocked_total_observations,
    COUNTIF(result_state = 'BLOCKED') AS blocked_count
  FROM `{{ var.project_id }}.int.ooni_experiment_results`
  WHERE country = '{{ var.iso2 }}'
    -- ADR-0017 (2026-11-22): leave out observations whose measurement
    -- OONI's current scoring code gives zero accuracy, from the
    -- denominator as well as the BLOCKED count. Same filter as
    -- marts.fact_ooni_censorship_signals.
    AND ooni_zero_accuracy_rule_id IS NULL
  GROUP BY week_start_date, test_name
),

-- FULL OUTER JOIN: a (week, test_name) missing from one series is a real,
-- honest NULL below (no data that week for that series), not a fabricated
-- zero -- matching this project's established regime_* passthrough
-- discipline (fact_country_pressure_daily.sql).
combined AS (
  SELECT
    COALESCE(a.week_start_date, b.week_start_date) AS week_start_date,
    COALESCE(a.test_name, b.test_name) AS test_name,
    a.anomalous_total_scored,
    a.anomalous_count,
    SAFE_DIVIDE(a.anomalous_count, a.anomalous_total_scored) AS anomalous_rate,
    b.blocked_total_observations,
    b.blocked_count,
    SAFE_DIVIDE(b.blocked_count, b.blocked_total_observations) AS blocked_rate
  FROM anomalous_weekly AS a
  FULL OUTER JOIN blocked_weekly AS b
    USING (week_start_date, test_name)
),

with_baselines AS (
  SELECT
    c.*,
    AVG(anomalous_rate) OVER anomalous_12w AS anomalous_baseline_rate_12w,
    STDDEV_SAMP(anomalous_rate) OVER anomalous_12w AS anomalous_baseline_stddev_12w,
    COUNT(anomalous_rate) OVER anomalous_12w AS anomalous_baseline_weeks_12w,
    AVG(blocked_rate) OVER blocked_12w AS blocked_baseline_rate_12w,
    STDDEV_SAMP(blocked_rate) OVER blocked_12w AS blocked_baseline_stddev_12w,
    COUNT(blocked_rate) OVER blocked_12w AS blocked_baseline_weeks_12w
  FROM combined AS c
  -- v2 (P1B2-012): calendar frame, the 12 weeks before this one.
  -- 84 = baseline_window_weeks (12) x 7 days; BigQuery's RANGE frame needs
  -- a literal, so change both together. The ORDER BY is in days, so a
  -- missing week shortens the window instead of reaching further back.
  WINDOW
    anomalous_12w AS (
      PARTITION BY test_name
      ORDER BY UNIX_DATE(week_start_date)
      RANGE BETWEEN 84 PRECEDING AND 1 PRECEDING
    ),
    blocked_12w AS (
      PARTITION BY test_name
      ORDER BY UNIX_DATE(week_start_date)
      RANGE BETWEEN 84 PRECEDING AND 1 PRECEDING
    )
),

with_effective_variance AS (
  SELECT
    b.*,
    GREATEST(COALESCE(NULLIF(b.anomalous_baseline_stddev_12w, 0), 0), t.baseline_stddev_floor)
      AS anomalous_baseline_stddev_effective,
    GREATEST(COALESCE(NULLIF(b.blocked_baseline_stddev_12w, 0), 0), t.baseline_stddev_floor)
      AS blocked_baseline_stddev_effective
  FROM with_baselines AS b
  CROSS JOIN thresholds AS t
)

SELECT
  TO_HEX(MD5(CONCAT(CAST(week_start_date AS STRING), '|', test_name))) AS feature_id,
  week_start_date,
  '{{ var.iso2 }}' AS country,
  test_name,
  'week_start_date_test_name' AS feature_grain,

  anomalous_total_scored,
  anomalous_count,
  anomalous_rate,
  anomalous_baseline_rate_12w,
  anomalous_baseline_stddev_12w,
  anomalous_baseline_weeks_12w,
  anomalous_baseline_stddev_effective,
  SAFE_DIVIDE(anomalous_rate - anomalous_baseline_rate_12w, anomalous_baseline_stddev_effective)
    AS anomalous_zscore_12w,
  LEAST(1.0, SAFE_DIVIDE(anomalous_total_scored, target_scored_measurements_per_week))
    AS anomalous_sample_quality_score,
  COALESCE(anomalous_baseline_weeks_12w, 0) < min_baseline_weeks AS anomalous_sparse_baseline_flag,
  COALESCE(anomalous_total_scored, 0) < min_measurements_per_week AS anomalous_low_sample_flag,

  blocked_total_observations,
  blocked_count,
  blocked_rate,
  blocked_baseline_rate_12w,
  blocked_baseline_stddev_12w,
  blocked_baseline_weeks_12w,
  blocked_baseline_stddev_effective,
  SAFE_DIVIDE(blocked_rate - blocked_baseline_rate_12w, blocked_baseline_stddev_effective)
    AS blocked_zscore_12w,
  LEAST(1.0, SAFE_DIVIDE(blocked_total_observations, target_observations_per_week))
    AS blocked_sample_quality_score,
  COALESCE(blocked_baseline_weeks_12w, 0) < min_baseline_weeks AS blocked_sparse_baseline_flag,
  COALESCE(blocked_total_observations, 0) < min_measurements_per_week AS blocked_low_sample_flag,

  TO_JSON_STRING(STRUCT(
    baseline_window_weeks,
    min_baseline_weeks,
    min_measurements_per_week,
    baseline_stddev_floor,
    target_scored_measurements_per_week,
    target_observations_per_week
  )) AS guardrail_config_json,
  'ooni_weekly_signals_v2' AS feature_version,
  CURRENT_TIMESTAMP() AS computed_at
FROM with_effective_variance
CROSS JOIN thresholds;
