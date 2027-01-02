/* @bruin
name: stg.ooni_measurement_summary
type: bq.sql
connection: bigquery-default

tags:
  - staging_bq
  - dataset_ooni_measurements
  - ooni_verdict_phase_1

description: |
  TD-87 Phase 1 (2026-08-15). Surfaces each OONI test's own summary verdict
  fields (the field the probe itself computes and submits) as typed
  nullable columns. Grain: one row per measurement_id, 1:1 with
  stg.ooni_measurements (this is a wide SELECT, not a filter -- every
  measurement gets a row here regardless of test_name).

  This was strictly additive when written: int.ooni_experiment_results.sql,
  result_state, and the existing downstream marts and Streamlit pages were
  untouched. Corrected 2026-12-16 (audit Phase 1a, P1A-002): the original
  "NO CONSUMER YET" claim is out of date. Consumers today are
  int.ooni_measurement_verdicts_candidate (Phase 2 verdict layer),
  reporting.ooni_data_freshness, and tests under tests/ that read this
  table or its SQL.

  Field vocabulary verified live against Kenya's actual corpus before
  writing this SQL (TD-87 Phase 1/2 relay session, 2026-08-15), not
  assumed -- see reports.md for the full sampling methodology. Real
  findings that changed this asset from the original design hypothesis:

  - Only 6 test_name values exist in CLIO's entire ingested corpus:
    dnscheck, whatsapp, telegram, psiphon, signal, tor. web_connectivity
    and facebook_messenger have ZERO rows -- confirmed absent from both
    this staging layer and the raw landing table
    (civil_liberties_staging.ooni_measurements), not a filtering
    artifact. Their columns below (wc_*, facebook_*) are built for
    structural/forward-compatibility reasons (the CONFIRMED verdict
    concept in Phase 2 is deliberately web_connectivity-only) and are
    verified against OONI's own published spec
    (ooni/spec ts-017-web-connectivity.md, ts-019-facebook-messenger.md,
    fetched live) rather than CLIO's own data, since none exists yet.
  - signal_backend_status / whatsapp_*_status / telegram_web_status take
    exactly two live values, 'ok' or 'blocked' -- no third value, no NULL,
    confirmed by full GROUP BY across each test's entire corpus.
  - whatsapp_endpoints_blocked / whatsapp_endpoints_dns_inconsistent are
    ARRAYS of endpoint hostnames (e.g. ["e11.whatsapp.net", ...]), not
    booleans as originally hypothesized -- extracted here as integer
    array-length counts (dns_inconsistent is always empty, 0/51,394 rows,
    in live Kenya data; blocked ranges 0-16).
  - telegram_tcp_blocking / telegram_http_blocking ARE real booleans
    ("true"/"false" JSON literals), matching the original hypothesis.
  - psiphon has no test-specific failure field distinct from the generic
    test_keys.failure path -- extracted as psiphon_failure, confirmed
    NOT redundant with the top-level `failure` column (see below).
  - dnscheck: the real signal is the top-level convenience field
    $.bootstrap_failure, NOT the nested $.bootstrap.failure (that nested
    path is 100% NULL in live data despite bootstrap_failure itself being
    populated for ~9.4K/1.1M rows) -- a genuine divergence from a naive
    reading of the JSON shape, caught by checking both paths live.
  - The stg.ooni_measurements.failure column (measurement_failure below)
    is confirmed 100% NULL across all 1,354,848 live rows, all 6 test
    types -- genuinely dead, exactly as flagged before this session.
    ooni_raw.py's `obj.get("failure")` never finds a value in the raw
    JSON OONI actually ships for any test type in this corpus.
  - engine_version: corrected 2026-12-16 (audit Phase 1a, P1A-002). The
    original note here said engine_version does not exist in the raw JSON.
    It does, at $.annotations.engine_version in raw_measurement, non-null
    on every signal, telegram, whatsapp and psiphon row; OONI's SIG-B5
    rule reads it (int.ooni_zero_accuracy_measurements). It is not
    extracted into this table. test_version (already typed on
    stg.ooni_measurements) is carried through below since it is required
    to join marts.dim_ooni_probe_version_accuracy in Phase 2;
    software_version (the OONI Probe app version) is a different concept.
  - tor's targets and dnscheck's lookups are both dicts keyed by an
    opaque/URL-shaped key (same blocker as TD-47) -- confirmed live,
    genuinely not extractable via a fixed JSONPath. Neither is attempted
    here, per this phase's explicit scope; dnscheck's bootstrap layer
    (not the per-resolver lookups detail) is still extracted.

  TD-93 (2026-08-15): added signal_legacy_endpoint_nxdomain_only, a new
  boolean column distinguishing NXDOMAIN failures attributable only to a
  legacy/deprecated Signal hostname (per OONI's own current spec) from
  ones corroborated by a real, currently-tested endpoint also failing --
  consumed by int.ooni_measurement_verdicts_candidate.sql to fix a
  substantial Signal ANOMALOUS overcount found via external validation
  against OONI's own real classification. See that asset's header and
  reports.md's 2026-08-15 TD-93 entry for the full finding.

  TD-105 (2026-08-21): added whatsapp_web_accessible, recomputing web-check
  accessibility directly from $.requests[]'s https://web.whatsapp.com/
  entry instead of trusting the probe-submitted whatsapp_web_status field,
  which is unreliable at probe test_version=0.9.0 (a plain-HTTP-leg check
  removed entirely in 0.11.0). whatsapp_web_status/whatsapp_web_failure are
  left in place, untouched, for diagnostic/backward-compatibility value --
  only int.ooni_measurement_verdicts_candidate.sql's whatsapp arm is
  repointed to the new column. See that asset's header and reports.md's
  2026-08-21 TD-105 entry for the full finding, including why bugs (b)
  (whatsapp_endpoints_blocked_count) and (c) (registration_server_status)
  were investigated and deliberately left untouched at the time.

  TD-126 (2026-08-30): added whatsapp_registration_accessible, the same
  fix bug (c) above was flagged but never given -- a 2026-08-30
  characterization session (read-only, then a same-day build session)
  found registration_server_status shares TD-105 bug (a)/(b)'s exact
  shape: OONI's own backend fastpath scorer explicitly disables reading
  it, citing the same probe bug already cited for bug (b)
  (ooni/probe-engine#341), and instead recomputes accessibility from
  $.requests[]'s own https://v.whatsapp.net/v2/register entry's failure
  field. Population is small and fully characterized (not estimated): of
  278 registration_server_status='blocked' sole-driver rows, exactly 2
  have a genuinely non-null request failure (both real, matching HTTP 503
  responses from v.whatsapp.net -- transport succeeded, only the probe's
  own higher-level status field disagrees); the other 276 have a real
  transport failure and are unaffected, matching TD-105's own "89%
  genuinely correct" figure for this field. registration_server_status/
  registration_server_failure are left in place, untouched, for
  diagnostic/backward-compatibility value -- same convention as
  whatsapp_web_status/whatsapp_web_failure above; only int.ooni_
  measurement_verdicts_candidate.sql's whatsapp arm is repointed to the
  new column. See that asset's header and reports.md's 2026-08-30 TD-126
  session entries (characterization and build) for the full account.

depends:
  - stg.ooni_measurements

materialization:
  type: table
  strategy: create+replace
  partition_by: measurement_date
  cluster_by:
    - country
    - test_name

custom_checks:
  - name: web_connectivity_and_facebook_messenger_still_dormant
    description: |
      TD-91 (2026-08-16), Task E. web_connectivity/facebook_messenger's
      wc_*/facebook_* extraction above was built and verified only
      against OONI's own spec docs (ts-017-web-connectivity.md,
      ts-019-facebook-messenger.md), never against real data -- CLIO's
      corpus has had zero rows of either test type since ingestion began
      (confirmed 2026-08-15, TD-87 Phase 1). This check's own FAILURE
      (either count going nonzero) is itself the actionable signal, not
      a problem to silence: it means one of these test types has started
      arriving for real, and before trusting ANY verdict this asset or
      int.ooni_measurement_verdicts derives for it, re-run the same
      live-sampling verification the 6 real test types got in the
      TD-87 Phase 1 session (per-test-type field presence and real
      values, sampled directly from the new rows) -- do NOT assume the
      spec-derived extraction above is correct until confirmed. Pay
      particular attention to web_connectivity's test_keys.blocking: it
      is polymorphic per OONI's own spec (`optional<string|bool>` -- the
      literal boolean `false` when clean, or one of several strings when
      anomalous), and this asset's wc_blocking extraction has never been
      checked against a real value of either shape.
    query: |
      SELECT COUNTIF(test_name IN ('web_connectivity', 'facebook_messenger'))
      FROM `{{ var.project_id }}.stg.ooni_measurement_summary`
    value: 0
  - name: rows_match_source_by_test_and_month
    description: TD-194. Counts the groups of test and month that are only here or only in stg.ooni_measurements, or whose row counts differ; 1 when both are empty. Must stay 0.
    query: |
      WITH here AS (
        SELECT
          IFNULL(test_name, 'none') AS test_name,
          IFNULL(FORMAT_DATE('%Y-%m', measurement_date), 'none') AS month,
          COUNT(*) AS n
        FROM `{{ var.project_id }}.stg.ooni_measurement_summary`
        GROUP BY 1, 2
      ),
      source AS (
        SELECT
          IFNULL(test_name, 'none') AS test_name,
          IFNULL(FORMAT_DATE('%Y-%m', measurement_date), 'none') AS month,
          COUNT(*) AS n
        FROM `{{ var.project_id }}.stg.ooni_measurements`
        GROUP BY 1, 2
      )
      SELECT COUNTIF(here.n IS DISTINCT FROM source.n) + IF(COUNT(*) = 0, 1, 0)
      FROM here
      FULL OUTER JOIN source USING (test_name, month)
    value: 0
  - name: only_the_configured_country
    description: TD-194. Counts rows of any other country than the one the run is for, or 1 when the table is empty. Must stay 0.
    query: |
      SELECT COUNTIF(country IS DISTINCT FROM '{{ var.iso2 }}') + IF(COUNT(*) = 0, 1, 0)
      FROM `{{ var.project_id }}.stg.ooni_measurement_summary`
    value: 0

columns:
  - name: measurement_id
    type: string
    checks:
      - name: not_null
      - name: unique
  - name: test_name
    type: string
    checks:
      - name: not_null
@bruin */

WITH measurements AS (
  SELECT *
  FROM `{{ var.project_id }}.stg.ooni_measurements`
)

SELECT
  measurement_id,
  test_name,
  probe_asn,
  probe_network_name,
  country,
  measurement_date,
  measurement_start_time,
  test_version,
  failure AS measurement_failure,

  -- web_connectivity (ooni/spec ts-017-web-connectivity.md, 2024-02-14-001
  -- -- 0 live rows in CLIO's corpus as of 2026-08-15, verified against
  -- spec rather than live data; blocking is optional<string|bool>: the
  -- literal bool `false` when clean, or a string ('dns'/'tcp_ip'/
  -- 'http-diff'/'http-failure') when anomalous -- extracted as a string
  -- via JSON_VALUE so both shapes land as text ('false' or the reason).
  JSON_VALUE(raw_test_keys, '$.blocking') AS wc_blocking,
  SAFE_CAST(JSON_VALUE(raw_test_keys, '$.accessible') AS BOOL) AS wc_accessible,
  JSON_VALUE(raw_test_keys, '$.dns_consistency') AS wc_dns_consistency,
  SAFE_CAST(JSON_VALUE(raw_test_keys, '$.body_proportion') AS FLOAT64) AS wc_body_proportion,
  SAFE_CAST(JSON_VALUE(raw_test_keys, '$.status_code_match') AS BOOL) AS wc_status_code_match,
  SAFE_CAST(JSON_VALUE(raw_test_keys, '$.headers_match') AS BOOL) AS wc_headers_match,
  SAFE_CAST(JSON_VALUE(raw_test_keys, '$.title_match') AS BOOL) AS wc_title_match,
  JSON_VALUE(raw_test_keys, '$.control_failure') AS wc_control_failure,

  -- signal (ts-029-signal.md) -- signal_backend_status in {'ok','blocked'}
  -- only, confirmed live across all 50,454 rows, no NULLs, no third value.
  JSON_VALUE(raw_test_keys, '$.signal_backend_status') AS signal_backend_status,
  JSON_VALUE(raw_test_keys, '$.signal_backend_failure') AS signal_backend_failure,

  -- TD-93 (2026-08-15). ts-029-signal.md's CURRENT spec (2023-12-01-001,
  -- fetched live from raw.githubusercontent.com/ooni/spec) names exactly
  -- four tested backend endpoints: cdsi.signal.org, chat.signal.org,
  -- sfu.voip.signal.org, storage.signal.org. Two hostnames the live probe
  -- still queries -- textsecure-service.whispersystems.org (Signal's
  -- pre-rebrand legacy backend domain) and api.directory.signal.org --
  -- are NOT among them. Live data confirms both are structurally dead:
  -- textsecure-service.whispersystems.org resolved successfully in every
  -- Kenya measurement through 2023-10, then NXDOMAINed in 100% of
  -- measurements every single month from 2023-12 through 2025-06 (a clean
  -- one-time retirement signature, not intermittent interference);
  -- api.directory.signal.org NXDOMAINs in 100% of measurements across
  -- CLIO's entire ingestion window with zero successes ever. The four
  -- current-spec endpoints resolve successfully >99% of the time
  -- throughout, confirmed per-hostname, per-month.
  --
  -- This flag is TRUE only when signal_backend_failure = 'dns_nxdomain_error'
  -- AND none of the four current-spec endpoints' own queries also show
  -- dns_nxdomain_error in the same measurement -- i.e. the nxdomain is
  -- attributable ONLY to a legacy/out-of-spec hostname, not corroborated
  -- by a real, currently-tested endpoint also failing to resolve. This is
  -- deliberately narrower than "any failure on a legacy hostname": a
  -- matched-pair check against OONI's own real anomaly/failure booleans
  -- (66 sampled measurements, /api/v1/measurements) found that broader
  -- rule wrong -- generic_timeout_error/connection_reset/network_unreachable
  -- failures against the SAME legacy hostnames still agree with OONI's own
  -- anomaly=true classification (OONI's backend still trusts a timeout/
  -- reset as a real signal even against a legacy hostname; only NXDOMAIN,
  -- which specifically means "this domain has no DNS records at all," is
  -- treated as untrustworthy noise). The nxdomain-specific, current-spec-
  -- corroboration-checked version of this rule reached 100% substantive
  -- agreement (66/66) against OONI's real classification in that sample --
  -- see reports.md's 2026-08-15 TD-93 session entry for the full
  -- methodology and the broader rule's measured failure mode.
  test_name = 'signal'
    AND JSON_VALUE(raw_test_keys, '$.signal_backend_failure') = 'dns_nxdomain_error'
    AND NOT EXISTS (
      SELECT 1
      FROM UNNEST(JSON_EXTRACT_ARRAY(raw_test_keys, '$.queries')) AS q
      WHERE JSON_EXTRACT_SCALAR(q, '$.hostname') IN (
          'cdsi.signal.org', 'chat.signal.org', 'sfu.voip.signal.org', 'storage.signal.org'
        )
        AND JSON_EXTRACT_SCALAR(q, '$.failure') = 'dns_nxdomain_error'
    ) AS signal_legacy_endpoint_nxdomain_only,

  -- whatsapp (ts-018-whatsapp.md) -- three status fields, each in
  -- {'ok','blocked'} only, confirmed live. The two "list of affected
  -- endpoints" fields are arrays, not booleans -- extracted as counts.
  -- test_anomaly_flag is derived in int.ooni_measurement_verdicts_candidate
  -- (not int.ooni_measurement_verdicts, which is a SELECT * copy), and
  -- TD-105 removed both counts from its whatsapp OR-chain, so neither
  -- count drives a verdict today (corrected 2026-12-16, P1A-002).
  JSON_VALUE(raw_test_keys, '$.whatsapp_endpoints_status') AS whatsapp_endpoints_status,
  JSON_VALUE(raw_test_keys, '$.whatsapp_web_status') AS whatsapp_web_status,
  JSON_VALUE(raw_test_keys, '$.whatsapp_web_failure') AS whatsapp_web_failure,
  JSON_VALUE(raw_test_keys, '$.registration_server_status') AS registration_server_status,
  JSON_VALUE(raw_test_keys, '$.registration_server_failure') AS registration_server_failure,
  ARRAY_LENGTH(IFNULL(JSON_QUERY_ARRAY(raw_test_keys, '$.whatsapp_endpoints_blocked'), ARRAY<STRING>[]))
    AS whatsapp_endpoints_blocked_count,
  ARRAY_LENGTH(IFNULL(JSON_QUERY_ARRAY(raw_test_keys, '$.whatsapp_endpoints_dns_inconsistent'), ARRAY<STRING>[]))
    AS whatsapp_endpoints_dns_inconsistent_count,

  -- TD-105 (2026-08-21): whatsapp_web_status is unreliable at probe
  -- test_version 0.9.0 -- that probe version tests plain
  -- http://web.whatsapp.com/ and marks the whole web check "failed"
  -- (whatsapp_web_failure='http_unexpected_status_code') whenever the
  -- response isn't exactly HTTP 302, regardless of whether the HTTPS
  -- leg of the same URL succeeded. OONI's own backend scorer never reads
  -- whatsapp_web_status -- it recomputes accessibility straight from
  -- each request's own raw `failure` field. Probe 0.11.0 removes the
  -- flawed plain-HTTP check entirely; confirmed live that every 0.11.0
  -- whatsapp_web_status='blocked' row's whatsapp_web_failure already
  -- matches this same $.requests[] HTTPS-leg failure field exactly
  -- (40/40 sampled), so this recomputation is a no-op for 0.11.0 and
  -- only changes behavior for 0.9.0 rows where the HTTPS leg actually
  -- succeeded. LOGICAL_AND over the (confirmed, live) at-most-one
  -- matching entry: TRUE if that entry's failure is null (accessible),
  -- FALSE if non-null (a real HTTPS-leg failure), NULL if no entry
  -- matches the URL at all -- confirmed 0/51,394 rows hit that case
  -- today, kept as a defensive default-safe fallback rather than
  -- assumed impossible. See reports.md's TD-105 session entry.
  (
    SELECT LOGICAL_AND(JSON_VALUE(elem, '$.failure') IS NULL)
    FROM UNNEST(JSON_EXTRACT_ARRAY(raw_test_keys, '$.requests')) AS elem
    WHERE JSON_VALUE(elem, '$.request.url') = 'https://web.whatsapp.com/'
  ) AS whatsapp_web_accessible,

  -- TD-126 (2026-08-30): same pattern as whatsapp_web_accessible directly
  -- above, applied to the registration-server check instead of the web
  -- check. registration_server_status is the probe's OWN self-reported
  -- field (probe-cli internal/experiment/whatsapp/whatsapp.go: defaults
  -- to 'blocked', only flips to 'ok' if the probe's own higher-level
  -- urlgetter Failure judgment is nil -- a different, higher layer than
  -- the raw per-request failure field below). OONI's own backend fastpath
  -- scorer (ooni/pipeline af/fastpath/fastpath/core.py,
  -- score_measurement_whatsapp()) never reads registration_server_status
  -- -- that whole family of raw probe-submitted fields is explicitly
  -- commented out there, citing "Disabled due to bug in the probe
  -- https://github.com/ooni/probe-engine/issues/341" -- the same bug
  -- already cited to justify removing whatsapp_endpoints_blocked_count
  -- (TD-105 build, 2026-08-22). OONI instead recomputes accessibility
  -- straight from $.requests[]'s own https://v.whatsapp.net/v2/register
  -- entry's failure field, ignoring the actual HTTP status code returned.
  -- Confirmed live and by hand-reproducing OONI's own scorer logic
  -- against real disagreeing measurements (TD-126 characterization
  -- session, 2026-08-30): of the 278-row registration_server_status=
  -- 'blocked' sole-driver population, exactly 2 rows have a genuinely
  -- non-null raw request failure (transport succeeded -- both show a
  -- real HTTP 503 from v.whatsapp.net/v2/register -- yet the probe's own
  -- higher-level field still marks 'blocked'); the other 276 have a real,
  -- matching transport failure and are unaffected by this column (TD-105's
  -- own "89% genuinely correct" figure for this field holds -- this is a
  -- narrow exception, not a broad recharacterization). Same null-handling
  -- convention as whatsapp_web_accessible directly above: NULL if no
  -- matching request entry exists (not observed live for this URL as of
  -- this session, but not assumed impossible either), TRUE/FALSE from
  -- LOGICAL_AND otherwise. See reports.md's 2026-08-30 TD-126 session
  -- entries (characterization and build) for the full account.
  (
    SELECT LOGICAL_AND(JSON_VALUE(elem, '$.failure') IS NULL)
    FROM UNNEST(JSON_EXTRACT_ARRAY(raw_test_keys, '$.requests')) AS elem
    WHERE JSON_VALUE(elem, '$.request.url') = 'https://v.whatsapp.net/v2/register'
  ) AS whatsapp_registration_accessible,

  -- telegram (ts-020-telegram.md) -- tcp/http blocking are real JSON
  -- booleans, confirmed live ("true"/"false" literals, not strings).
  SAFE_CAST(JSON_VALUE(raw_test_keys, '$.telegram_tcp_blocking') AS BOOL) AS telegram_tcp_blocking,
  SAFE_CAST(JSON_VALUE(raw_test_keys, '$.telegram_http_blocking') AS BOOL) AS telegram_http_blocking,
  JSON_VALUE(raw_test_keys, '$.telegram_web_status') AS telegram_web_status,
  JSON_VALUE(raw_test_keys, '$.telegram_web_failure') AS telegram_web_failure,

  -- facebook_messenger (ts-019-facebook-messenger.md) -- 0 live rows in
  -- CLIO's corpus, verified against spec only (both optional<bool>).
  SAFE_CAST(JSON_VALUE(raw_test_keys, '$.facebook_dns_blocking') AS BOOL) AS facebook_dns_blocking,
  SAFE_CAST(JSON_VALUE(raw_test_keys, '$.facebook_tcp_blocking') AS BOOL) AS facebook_tcp_blocking,

  -- psiphon (ts-015-psiphon.md) -- $.failure here is psiphon's own
  -- test_keys-level failure path, CONFIRMED NOT redundant with the
  -- (always-NULL) top-level measurement_failure above -- 863/50,673 live
  -- rows are non-NULL here, carrying real failure strings
  -- (unknown_failure:.../generic_timeout_error/eof_error/etc.).
  JSON_VALUE(raw_test_keys, '$.failure') AS psiphon_failure,
  SAFE_CAST(JSON_VALUE(raw_test_keys, '$.bootstrap_time') AS FLOAT64) AS psiphon_bootstrap_time,
  SAFE_CAST(JSON_VALUE(raw_test_keys, '$.max_runtime') AS FLOAT64) AS psiphon_max_runtime,

  -- dnscheck (ts-028-dnscheck.md), bootstrap layer only -- per-resolver
  -- `lookups` (dict keyed by resolver URL) deliberately not extracted
  -- this phase, same blocker class as TD-47. Real signal is the
  -- top-level $.bootstrap_failure convenience field; the nested
  -- $.bootstrap.failure path is 100% NULL in live data (confirmed by
  -- direct comparison, not assumed) despite bootstrap_failure itself
  -- being populated for ~9.4K/1.1M rows.
  JSON_VALUE(raw_test_keys, '$.bootstrap_failure') AS dnscheck_bootstrap_failure

  -- tor (ts-023-tor.md): no fields extracted this phase -- $.targets is a
  -- dict keyed by opaque "ip:port" target identifiers, same blocker class
  -- as dnscheck's lookups and TD-47, confirmed live. Note for a future
  -- phase: tor also exposes non-dict-keyed top-level summary counters
  -- (or_port_accessible/or_port_total/obfs4_accessible/obfs4_total/
  -- dir_port_accessible/dir_port_total) that could give a simple
  -- aggregate anomaly signal without touching `targets` at all -- not
  -- built here, out of this phase's explicit scope, flagged as a lead.

FROM measurements;
