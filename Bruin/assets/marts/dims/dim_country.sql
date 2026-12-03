/* @bruin
tags:
  - marts_bq
name: marts.dim_country
type: bq.sql
connection: bigquery-default

description: |
  Canonical country dimension for observability analysis.
  Standardizes source country labels into normalized ISO-based geography keys
  and analytical scope classifications.

  COUNTRY-LITERAL POLICY (2026-07-06): the normalized CTE below is the ONE
  designated location in the SQL pipeline where raw country literals
  ('KE', 'KENYA', 'CD', ...) may appear -- they are normalization mapping
  DATA (raw source value -> canonical name/iso2), not scope filters.
  Every scope filter elsewhere must use {{ var.country }} / {{ var.iso2 }}
  from pipeline.yml. Enforced by
  Bruin/scripts/country_literal_check/check_country_literals.py, whose
  allowlist names this file.

materialization:
  type: table
  strategy: create+replace

columns:
  - name: raw_country
    type: string
    description: Country value exactly as it appears in a source table (UNION DISTINCT over stg.lumen_requests, int.ooni_experiment_results, stg.google_transparency_requests and stg.google_transparency_detailed). One row per distinct value (the grain); several values can map to the same country_key.
    checks:
      - name: not_null
      - name: unique

depends:
  - stg.lumen_requests
  - int.ooni_experiment_results
  - stg.google_transparency_requests
  - stg.google_transparency_detailed
@bruin */

WITH raw AS (

    SELECT country AS raw_country FROM `stg.lumen_requests`
    UNION DISTINCT
    -- Repointed off int.ooni_signals (retired 2026-07-06, TD-56) to the live
    -- OONI interpretation table; both expose the same country values.
    SELECT country FROM `int.ooni_experiment_results`
    UNION DISTINCT
    SELECT country FROM `stg.google_transparency_requests`
    UNION DISTINCT
    SELECT country_region FROM `stg.google_transparency_detailed`

),

normalized AS (

    SELECT
        raw_country,

        CASE
            WHEN UPPER(raw_country) IN ('KE', 'KENYA') THEN 'Kenya'
            WHEN UPPER(raw_country) IN ('CD', 'COD', 'DEMOCRATIC REPUBLIC OF CONGO') THEN 'Democratic Republic of the Congo'
            ELSE raw_country
        END AS country_name,

        CASE
            WHEN UPPER(raw_country) IN ('KE', 'KENYA') THEN 'KE'
            WHEN UPPER(raw_country) IN ('CD', 'COD', 'DEMOCRATIC REPUBLIC OF CONGO') THEN 'CD'
            ELSE NULL
        END AS iso2

    FROM raw

)

SELECT
    CONCAT('CTRY_', COALESCE(iso2, 'UNK')) AS country_key,
    raw_country,
    country_name,
    iso2,

    CASE
        WHEN iso2 = '{{ var.iso2 }}' THEN 'PRIMARY_OBSERVATION_SCOPE'
        WHEN iso2 IS NOT NULL THEN 'REGIONAL_CONTEXT'
        ELSE 'UNCLASSIFIED'
    END AS analytical_scope

FROM normalized