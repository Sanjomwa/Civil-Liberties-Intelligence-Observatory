/* @bruin
name: features.ooni_coverage_weekly
type: bq.sql
connection: bigquery-default

tags:
  - features

description: |
  TD-175 (2026-12-03): weekly OONI coverage record. One row per
  country x test_name x probe_asn x week_start, counting how many
  measurements CLIO holds and how they split by verdict.

  This is a coverage record with no threshold. It states how much
  measurement exists and makes no judgement about whether that is
  enough. A coverage floor is a method parameter, set in the method
  specification, not here. The table exists because a near-total
  shutdown silences OONI probes: few or no measurements in a week mean
  insufficient coverage, never "no interference". Downstream readers need
  an explicit count, including explicit zeros, to tell the two apart.

  Source: int.ooni_measurement_verdicts only. It carries test_name,
  country, probe_asn, measurement_date and ooni_verdict, and is 1:1 with
  stg.ooni_measurement_summary on measurement_id (checked live on
  2026-12-03: 1,354,848 rows on each side, 1,354,848 distinct ids, no
  unmatched rows, no attribute differences, no NULL probe_asn).
  probe_network_name exists but is deliberately not part of the grain
  (TD-166 found ties in network names).

  Week: ISO week, Monday start (DATE_TRUNC(measurement_date, ISOWEEK)).
  This is NOT the Saturday-anchored week used by
  features.ooni_weekly_signals; do not join the two tables on week
  columns without translating.

  Explicit zeros: every (country, test_name, probe_asn) combination that
  appears anywhere in the source gets a row for every ISO week from the
  week of the earliest measurement_date in the source to the week of the
  latest. The spine is taken from the data's own MIN/MAX, not hard-coded.
  A week with no measurements has zero counts and NULL first/last dates.
  The first and last weeks of the spine can be partial by calendar (the
  data need not start on a Monday or end on a Sunday).

  No country filter and no country literal: the table groups by whatever
  country values the source holds.

  Verdict split: measurement_count = scored_count + failed_count +
  unscored_count on every row. scored_count here means OK, ANOMALOUS or
  CONFIRMED only; it is NOT the same quantity as
  features.ooni_weekly_signals.anomalous_total_scored, which counts every
  non-NULL verdict including FAILED.

materialization:
  type: table
  strategy: create+replace

depends:
  - int.ooni_measurement_verdicts

columns:
  - name: country
    type: string
    description: Country code as held in int.ooni_measurement_verdicts. Part of the grain (country, test_name, probe_asn, week_start).
    checks:
      - name: not_null
  - name: test_name
    type: string
    description: OONI test name. Part of the grain.
    checks:
      - name: not_null
  - name: probe_asn
    type: integer
    description: Probe autonomous system number. Part of the grain.
    checks:
      - name: not_null
  - name: week_start
    type: date
    description: Monday that starts the ISO week, DATE_TRUNC(measurement_date, ISOWEEK). Part of the grain. Not the Saturday week of features.ooni_weekly_signals.
    checks:
      - name: not_null
  - name: measurement_count
    type: integer
    description: All measurements for this country, test, ASN and ISO week, whatever their verdict. 0 for a week with none.
  - name: scored_count
    type: integer
    description: Measurements with ooni_verdict OK, ANOMALOUS or CONFIRMED. Excludes FAILED, unlike anomalous_total_scored in features.ooni_weekly_signals.
  - name: failed_count
    type: integer
    description: Measurements with ooni_verdict FAILED.
  - name: unscored_count
    type: integer
    description: Measurements with ooni_verdict NULL. These are rows int.ooni_measurement_verdicts leaves without a verdict, namely tests with no verdict rule (tor, ooni_verdict_source NOT_IMPLEMENTED) and rows discarded by probe_accuracy_gate (DISCARDED_OONI_ZERO_ACCURACY, DISCARDED_BAD_PROBE_VERSION). Counted so that the three count columns add up to measurement_count.
  - name: days_with_measurements
    type: integer
    description: Distinct measurement_date values in the week. 0 exactly when measurement_count is 0.
  - name: first_date_in_week
    type: date
    description: Earliest measurement_date in the week. NULL when there are no measurements.
  - name: last_date_in_week
    type: date
    description: Latest measurement_date in the week. NULL when there are no measurements.

custom_checks:
  - name: one_row_per_country_test_asn_week
    description: TD-175. The grain (country, test_name, probe_asn, week_start) is unique. Must stay 0.
    query: |
      SELECT COUNT(*) - COUNT(DISTINCT TO_JSON_STRING(STRUCT(country, test_name, probe_asn, week_start)))
      FROM `{{ var.project_id }}.features.ooni_coverage_weekly`
    value: 0
@bruin */

WITH source AS (
    SELECT
        country,
        test_name,
        probe_asn,
        measurement_date,
        ooni_verdict
    FROM `{{ var.project_id }}.int.ooni_measurement_verdicts`
),

week_spine AS (
    SELECT week_start
    FROM (
        SELECT
            DATE_TRUNC(MIN(measurement_date), ISOWEEK) AS first_week,
            DATE_TRUNC(MAX(measurement_date), ISOWEEK) AS last_week
        FROM source
    ),
    UNNEST(GENERATE_DATE_ARRAY(first_week, last_week, INTERVAL 1 WEEK)) AS week_start
),

combinations AS (
    SELECT DISTINCT country, test_name, probe_asn
    FROM source
),

weekly AS (
    SELECT
        country,
        test_name,
        probe_asn,
        DATE_TRUNC(measurement_date, ISOWEEK) AS week_start,
        COUNT(*) AS measurement_count,
        COUNTIF(ooni_verdict IN ('OK', 'ANOMALOUS', 'CONFIRMED')) AS scored_count,
        COUNTIF(ooni_verdict = 'FAILED') AS failed_count,
        COUNTIF(ooni_verdict IS NULL) AS unscored_count,
        COUNT(DISTINCT measurement_date) AS days_with_measurements,
        MIN(measurement_date) AS first_date_in_week,
        MAX(measurement_date) AS last_date_in_week
    FROM source
    GROUP BY country, test_name, probe_asn, week_start
)

SELECT
    c.country,
    c.test_name,
    c.probe_asn,
    s.week_start,
    COALESCE(w.measurement_count, 0) AS measurement_count,
    COALESCE(w.scored_count, 0) AS scored_count,
    COALESCE(w.failed_count, 0) AS failed_count,
    COALESCE(w.unscored_count, 0) AS unscored_count,
    COALESCE(w.days_with_measurements, 0) AS days_with_measurements,
    w.first_date_in_week,
    w.last_date_in_week
FROM combinations AS c
CROSS JOIN week_spine AS s
LEFT JOIN weekly AS w
    ON w.country = c.country
    AND w.test_name = c.test_name
    AND w.probe_asn = c.probe_asn
    AND w.week_start = s.week_start
