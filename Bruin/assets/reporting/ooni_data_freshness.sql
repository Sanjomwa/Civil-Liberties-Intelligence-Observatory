/* @bruin
tags:
  - reporting

name: reporting.ooni_data_freshness
type: bq.sql
connection: bigquery-default

description: |
  TD-172 (2026-12-03): freshness record for the OONI measurements CLIO holds.
  One row per country x test_name, giving the first and last measurement
  date, the measurement count and how many days old the last measurement
  is. Built only from stg.ooni_measurement_summary's measurement_date,
  test_name and country columns.

  This is a record, not a monitor. CLIO's OONI data is a historical
  backfill (to June 2025) by design, so a large
  days_since_last_measurement is expected and is not a failure. No
  pass/fail staleness threshold is attached, deliberately.

  No country filter: the table groups by whatever country values
  stg.ooni_measurement_summary holds, so it never hard-codes a country.

materialization:
  type: table
  strategy: create+replace

depends:
  - stg.ooni_measurement_summary

columns:
  - name: country
    type: string
    description: Country code as held in stg.ooni_measurement_summary. Part of the grain (country, test_name).
    checks:
      - name: not_null
  - name: test_name
    type: string
    description: OONI test name. Part of the grain (country, test_name).
    checks:
      - name: not_null
  - name: first_measurement_date
    type: date
    description: Earliest measurement_date for this country and test.
  - name: last_measurement_date
    type: date
    description: Latest measurement_date for this country and test.
  - name: measurement_count
    type: integer
    description: Number of rows in stg.ooni_measurement_summary for this country and test.
  - name: days_since_last_measurement
    type: integer
    description: DATE_DIFF(CURRENT_DATE(), last_measurement_date, DAY), fixed at build time (see built_at), so it grows stale between builds. Informational only; no threshold applies, because the data is historical by design.
  - name: built_at
    type: timestamp
    description: CURRENT_TIMESTAMP() when this table was built.

custom_checks:
  - name: one_row_per_country_and_test_name
    description: TD-172. The grain (country, test_name) is unique. Must stay 0.
    query: |
      SELECT COUNT(*) - COUNT(DISTINCT TO_JSON_STRING(STRUCT(country, test_name)))
      FROM `{{ var.project_id }}.reporting.ooni_data_freshness`
    value: 0
@bruin */

SELECT
    country,
    test_name,
    MIN(measurement_date) AS first_measurement_date,
    MAX(measurement_date) AS last_measurement_date,
    COUNT(*) AS measurement_count,
    DATE_DIFF(CURRENT_DATE(), MAX(measurement_date), DAY) AS days_since_last_measurement,
    CURRENT_TIMESTAMP() AS built_at
FROM `{{ var.project_id }}.stg.ooni_measurement_summary`
GROUP BY country, test_name
