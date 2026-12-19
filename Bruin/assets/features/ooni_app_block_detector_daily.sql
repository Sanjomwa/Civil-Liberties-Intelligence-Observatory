/* @bruin
name: features.ooni_app_block_detector_daily
type: bq.sql
connection: bigquery-default

tags:
  - features_bq
  - dataset_ooni
  - app_block_detector

description: |
  Daily app-block detector (ADR-0016). One row per measurement_date x
  test_name for telegram, whatsapp and signal, on days with at least one
  qualifying baseline day (days without a baseline are omitted), from CLIO's own verdicts
  (int.ooni_measurement_verdicts, scored rows only: ooni_verdict IS NOT
  NULL). No OONI findings, reports or confirmed-blocking labels are used;
  the verdicts derive from fields OONI's probe writes.

  RULE (detector v1.1, ADR-0019; v1.0 was ADR-0016; change it only by a
  new ADR): rate r = ANOMALOUS / scored. Baseline = exact median r over
  days d-35 to d-8 with >= 20 scored measurements (the 7-day gap keeps a
  block's first week out of its own baseline). The median is
  PERCENTILE_CONT(r, 0.5), computed as an analytic function over the
  baseline days of each (d, test_name) and collapsed with ANY_VALUE in the
  GROUP BY; v1.0 used APPROX_QUANTILES(r, 2)[OFFSET(1)]. A day is flagged
  when n_scored >= 20, at least 14 baseline days, z >= 4 with
  z = (r - base) / sqrt(p(1-p)/n) and p = max(base, 0.02), and
  r - base >= 0.10.

  A test is measurable on a day when it has a row here with
  n_scored >= 20 and baseline_days >= 14, i.e. it could have been flagged.
  comparators_measurable (0-2) counts the other two apps measurable on at
  least one of d-1, d and d+1; comparators_measurable_tests lists them,
  sorted and comma-separated ('' when none).

  app_specific_flag: flagged, neither of the other two apps is flagged on
  the same day, the day before or the day after, and at least one of
  them is measurable in that window (v1.1). An app that could not have
  been flagged no longer counts as evidence of separation. This separates
  an app-level block from a general connectivity failure, in which all
  apps move together; it only partly separates them (a connectivity
  failure can still hit one app's measurements first). During the first
  Kenya Telegram block (2023-11-08 to 11-24) Signal had no rows, so the
  separation rests on WhatsApp alone (comparators_measurable = 1).

  The latest day's app_specific_flag is provisional: it looks one day
  ahead, so it can change when the next day loads.

  validation_status says whether a test's app_specific_flag has been
  checked against documented events, for days inside the checked period
  (checked_from to checked_to in features.detector_validation_v1); days
  outside it are 'unchecked'. 'checked_ke_2023_2025' (Telegram, Kenya
  only) comes from one run specified in advance, with v1.0, against the
  two documented exam-period Telegram blocks: two events, not a
  detection rate. The 2023 block (documented start 2023-11-08) was
  flagged from its documented first day. The 2024 block's documented
  start is 2024-11-01 (the earliest reported; OONI's own finding starts
  on 7 Nov); OONI measured Telegram on every day from 1 Nov at near-zero
  ANOMALOUS rates, the first flag is 2024-11-05, 6 Nov is not flagged,
  and flags run every day from 7 Nov to 27 Nov. Neither block is flagged
  on every day (2023: not 11, 12 or 18 Nov). v1.1 reproduces v1.0's
  Telegram flags and app-specific flags exactly. 'unchecked' means no
  check has been made; flags with this status must not be reported as
  findings. In that Kenya check, isolated one-day flags were more often
  unexplained than documented.

  r_anomalous_or_failed is reported alongside and is not used by the
  rule. It equals r_anomalous for these three apps, which have no FAILED
  verdicts in this data.

  LIMITS: built for multi-day blocks of an app; a one-day or partial block
  may not cross the thresholds. A flag is a candidate event, not a
  confirmed block, and never a statement about cause.

depends:
  - int.ooni_measurement_verdicts
  - features.detector_validation_v1

materialization:
  type: table
  strategy: create+replace

columns:
  - name: measurement_date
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
  - name: comparators_measurable
    type: integer
    description: Number of the other two apps (0-2) with a row here with n_scored >= 20 and baseline_days >= 14 on at least one of d-1, d and d+1, i.e. that could have been flagged. app_specific_flag needs at least 1 (v1.1).
    checks:
      - name: not_null
  - name: comparators_measurable_tests
    type: string
    description: The apps counted in comparators_measurable, sorted and comma-separated; empty string when none.
    checks:
      - name: not_null
  - name: validation_status
    type: string
    checks:
      - name: not_null
      - name: accepted_values
        value: [checked_ke_2023_2025, unchecked]
@bruin */

WITH daily AS (
  SELECT
    measurement_date AS d,
    test_name,
    COUNT(*) AS n_scored,
    COUNTIF(ooni_verdict = 'ANOMALOUS') AS n_anomalous,
    COUNTIF(ooni_verdict IN ('ANOMALOUS', 'FAILED')) AS n_anomalous_or_failed
  FROM `{{ var.project_id }}.int.ooni_measurement_verdicts`
  WHERE country = '{{ var.iso2 }}'
    AND test_name IN ('telegram', 'whatsapp', 'signal')
    AND ooni_verdict IS NOT NULL
  GROUP BY d, test_name
),

rates AS (
  SELECT
    *,
    SAFE_DIVIDE(n_anomalous, n_scored) AS r,
    SAFE_DIVIDE(n_anomalous_or_failed, n_scored) AS r_notok
  FROM daily
),

-- v1.1 (P1B2-022): exact median. PERCENTILE_CONT is analytic-only in
-- BigQuery, so it is computed per (d, test_name) over the baseline days
-- in base_days_r and collapsed with ANY_VALUE in base.
base_days_r AS (
  SELECT
    a.d,
    a.test_name,
    PERCENTILE_CONT(b.r, 0.5) OVER (PARTITION BY a.d, a.test_name) AS median_r
  FROM rates AS a
  JOIN rates AS b
    ON b.test_name = a.test_name
   AND b.d BETWEEN DATE_SUB(a.d, INTERVAL 35 DAY) AND DATE_SUB(a.d, INTERVAL 8 DAY)
   AND b.n_scored >= 20
),

base AS (
  SELECT
    d,
    test_name,
    ANY_VALUE(median_r) AS base_r,
    COUNT(*) AS base_days
  FROM base_days_r
  GROUP BY d, test_name
),

det AS (
  SELECT
    r.d, r.test_name, r.n_scored, r.n_anomalous, r.n_anomalous_or_failed,
    r.r, r.r_notok, b.base_r, b.base_days,
    SAFE_DIVIDE(
      r.r - b.base_r,
      SQRT(GREATEST(b.base_r, 0.02) * (1 - GREATEST(b.base_r, 0.02)) / r.n_scored)
    ) AS z,
    (r.n_scored >= 20 AND b.base_days >= 14
     AND SAFE_DIVIDE(
           r.r - b.base_r,
           SQRT(GREATEST(b.base_r, 0.02) * (1 - GREATEST(b.base_r, 0.02)) / r.n_scored)
         ) >= 4
     AND r.r - b.base_r >= 0.10) AS flag
  FROM rates AS r
  JOIN base AS b USING (d, test_name)
),

near AS (
  SELECT nd, ARRAY_AGG(DISTINCT test_name) AS flagged_tests
  FROM det,
  UNNEST(GENERATE_DATE_ARRAY(DATE_SUB(det.d, INTERVAL 1 DAY),
                             DATE_ADD(det.d, INTERVAL 1 DAY))) AS nd
  WHERE det.flag
  GROUP BY nd
),

-- v1.1 (P1B2-020): days on which each test could have been flagged,
-- spread over d-1..d+1 like near.
measurable AS (
  SELECT DISTINCT nd, det.test_name
  FROM det,
  UNNEST(GENERATE_DATE_ARRAY(DATE_SUB(det.d, INTERVAL 1 DAY),
                             DATE_ADD(det.d, INTERVAL 1 DAY))) AS nd
  WHERE det.n_scored >= 20 AND det.base_days >= 14
),

comparators AS (
  SELECT
    det.d,
    det.test_name,
    COUNT(m.test_name) AS comparators_measurable,
    IFNULL(STRING_AGG(m.test_name, ',' ORDER BY m.test_name), '') AS comparators_measurable_tests
  FROM det
  LEFT JOIN measurable AS m
    ON m.nd = det.d AND m.test_name != det.test_name
  GROUP BY det.d, det.test_name
)

SELECT
  det.d AS measurement_date,
  '{{ var.iso2 }}' AS country,
  det.test_name,
  det.n_scored,
  det.n_anomalous,
  det.n_anomalous_or_failed,
  ROUND(det.r, 4) AS r_anomalous,
  ROUND(det.r_notok, 4) AS r_anomalous_or_failed,
  ROUND(det.base_r, 4) AS baseline_r,
  det.base_days AS baseline_days,
  ROUND(det.z, 2) AS z,
  IFNULL(det.flag, FALSE) AS flag,
  c.comparators_measurable,
  c.comparators_measurable_tests,
  (IFNULL(det.flag, FALSE)
   AND (SELECT COUNTIF(t != det.test_name)
        FROM UNNEST(IFNULL(n.flagged_tests, ARRAY<STRING>[])) AS t) = 0
   AND c.comparators_measurable >= 1) AS app_specific_flag,
  'v1.1' AS detector_version,
  COALESCE(v.validation_status, 'unchecked') AS validation_status
FROM det
JOIN comparators AS c
  ON c.d = det.d AND c.test_name = det.test_name
LEFT JOIN near AS n ON n.nd = det.d
-- P1B2-023: a validation applies only inside its checked period.
LEFT JOIN `{{ var.project_id }}.features.detector_validation_v1` AS v
  ON v.test_name = det.test_name
 AND v.iso2 = '{{ var.iso2 }}'
 AND det.d BETWEEN v.checked_from AND v.checked_to
