/* @bruin
tags:
  - staging_bq
  - dataset_google_transparency_requests
name: stg.google_transparency_requests
type: bq.sql
connection: bigquery-default
description: Cleaned Google Transparency removal requests for Kenya (Jun 2023 – Jun 2025)
owner: civil-liberties-pipeline

depends:
  - load.google_transparency_requests_to_gcs

materialization:
  type: table
  strategy: create+replace

columns:
  - name: time_period
    type: string
    description: Reporting period label as published by Google (e.g. "January - June 2024"). Part of the grain (time_period, requestor, product, reason).
    checks:
      - name: not_null
  - name: requestor
    type: string
    description: Requestor category Google reports. Part of the grain (time_period, requestor, product, reason).
    checks:
      - name: not_null
  - name: product
    type: string
    description: Google product the removal requests concern. Part of the grain (time_period, requestor, product, reason).
    checks:
      - name: not_null
  - name: reason
    type: string
    description: Reason category Google assigns to the requests. Part of the grain (time_period, requestor, product, reason).
    checks:
      - name: not_null

custom_checks:
  - name: one_row_per_period_requestor_product_reason
    description: TD-171. The grain (time_period, requestor, product, reason) is unique, proven on live data 2026-12-03 (85 rows, 85 distinct keys; no three-column subset is unique). Must stay 0.
    query: |
      SELECT COUNT(*) - COUNT(DISTINCT TO_JSON_STRING(STRUCT(time_period, requestor, product, reason)))
      FROM `{{ var.project_id }}.stg.google_transparency_requests`
    value: 0
@bruin */

WITH base AS (
    SELECT
        time_period,
        country,
        cldr_territory,
        requestor,
        product,
        reason,
        number_of_requests,
        items_requested_removal,
        items_removed_legal,
        items_removed_policy,
        extracted_at,
        CASE
            WHEN REGEXP_CONTAINS(time_period, r'January\s*-\s*June\s+\d{4}')
                THEN DATE(CAST(REGEXP_EXTRACT(time_period, r'(\d{4})') AS INT64), 6, 1)
            WHEN REGEXP_CONTAINS(time_period, r'July\s*-\s*December\s+\d{4}')
                THEN DATE(CAST(REGEXP_EXTRACT(time_period, r'(\d{4})') AS INT64), 12, 1)
            ELSE SAFE.PARSE_DATE('%Y-%m', time_period)
        END AS period_date
    FROM `{{ var.project_id }}.{{ var.bq_dataset }}.google_transparency_requests`
    WHERE country = '{{ var.country }}'
       OR cldr_territory = '{{ var.iso2 }}'
),

raw AS (
    SELECT
        time_period,
        country,
        cldr_territory,
        requestor,
        product,
        reason,
        number_of_requests,
        items_requested_removal,
        items_removed_legal,
        items_removed_policy,
        extracted_at,
        period_date,
        EXTRACT(YEAR FROM period_date) AS year
    FROM base
    WHERE period_date IS NOT NULL
)

SELECT * FROM raw