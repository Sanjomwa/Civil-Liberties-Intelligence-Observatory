/* @bruin
tags:
  - staging_bq
  - dataset_google_transparency_detailed
name: stg.google_transparency_detailed
type: bq.sql
connection: bigquery-default
description: Cleaned Google Transparency detailed removal requests for Kenya (Jun 2023 – Jun 2025)
owner: civil-liberties-pipeline

depends:
  - load.google_transparency_detailed_to_gcs

materialization:
  type: table
  strategy: create+replace

columns:
  - name: period_ending
    type: string
    description: Reporting period end date as published by Google (YYYY-MM-DD string). Part of the grain (period_ending, product, reason).
    checks:
      - name: not_null
  - name: product
    type: string
    description: Google product the removal requests concern. Part of the grain (period_ending, product, reason).
    checks:
      - name: not_null
  - name: reason
    type: string
    description: Reason category Google assigns to the requests. Part of the grain (period_ending, product, reason).
    checks:
      - name: not_null

custom_checks:
  - name: one_row_per_period_product_reason
    description: TD-171. The grain (period_ending, product, reason) is unique, proven on live data 2026-12-03 (69 rows, 69 distinct keys; no two-column subset is unique). Must stay 0.
    query: |
      SELECT COUNT(*) - COUNT(DISTINCT TO_JSON_STRING(STRUCT(period_ending, product, reason)))
      FROM `{{ var.project_id }}.stg.google_transparency_detailed`
    value: 0
@bruin */

WITH raw AS (
    SELECT
        period_ending,
        country_region,
        cldr_territory_code,
        product,
        reason,
        total,
        extracted_at,
        PARSE_DATE('%Y-%m-%d', period_ending)                    AS period_date,
        EXTRACT(YEAR FROM PARSE_DATE('%Y-%m-%d', period_ending)) AS year
    FROM `{{ var.project_id }}.{{ var.bq_dataset }}.google_transparency_detailed`
    WHERE cldr_territory_code = '{{ var.iso2 }}'
)

SELECT * FROM raw
