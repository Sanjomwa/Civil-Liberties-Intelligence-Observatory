/* @bruin
name: int.ooni_experiment_results
type: bq.sql
connection: bigquery-default

tags:
  - int_bq
  - dataset_ooni

description: |
  OONI experiment results derived from protocol observations.
  Grain: one interpreted result per protocol observation.

depends:
  - stg.ooni_dns_observations
  - stg.ooni_tcp_observations
  - stg.ooni_tls_observations
  - stg.ooni_http_observations
  - marts.dim_tls_failure_evidence
  - marts.dim_tcp_failure_evidence
  - int.ooni_zero_accuracy_measurements

materialization:
  type: table
  strategy: create+replace

columns:
  - name: experiment_result_id
    type: string
    description: MD5 hash (hex) of observation_id, result_state and blocking_detail joined with '|'. Unique per row; the table's grain is one interpreted result per protocol observation.
    checks:
      - name: not_null
      - name: unique
  - name: observation_id
    type: string
    description: Identifier of the protocol observation (one DNS answer or lookup, TCP connection, TLS handshake or HTTP request) taken from the staging observation tables.
  - name: measurement_id
    type: string
    description: OONI measurement the observation belongs to. Many observations share one measurement_id.
  - name: country
    type: string
    description: Two-letter ISO 3166-1 country code of the probe.
  - name: probe_asn
    type: integer
    description: Autonomous system number of the network the probe ran on.
  - name: probe_network_name
    type: string
    description: Name of the probe's network as reported in the measurement.
  - name: test_name
    type: string
    description: OONI test that produced the measurement, for example signal, whatsapp, telegram or dnscheck.
  - name: test_version
    type: string
    description: Version of the OONI test that produced the measurement.
  - name: target
    type: string
    description: Input of the measurement (the URL or hostname the test was given); NULL when the test has no input.
  - name: measurement_start_time
    type: timestamp
    description: UTC time the probe started the measurement.
  - name: measurement_date
    type: date
    description: UTC calendar date of measurement_start_time.
  - name: protocol
    type: string
    description: Protocol layer of the observation. One of dns, tcp, tls, http.
  - name: observation_target
    type: string
    description: What the observation was about. dns - the queried hostname; tcp - the IP address; tls - the server name, or the IP address when there is none; http - the request URL, or the measurement target when there is none.
  - name: endpoint_ip
    type: string
    description: IP address involved. dns - the answer value; tcp and tls - the connected address; NULL for http.
  - name: endpoint_port
    type: integer
    description: Port of the connection for tcp and tls observations; NULL for dns and http.
  - name: failure_reason
    type: string
    description: Raw failure string the probe reported for the observation (DNS, TCP, TLS or HTTP failure); NULL when the observation reported no failure.
  - name: result_state
    type: string
    description: Interpretation of the single observation. BLOCKED (interference evidence, such as a bogon DNS answer, a TCP or TLS reset, a connection reset on a plain http:// request since 2026-12-16 (https:// resets stay UNKNOWN, as they are counted at the TLS layer), or HTTP 451), OK (including, since 2026-12-16, any HTTP response with a status code and no transport failure, as OONI scores it), DOWN (a DNS NXDOMAIN, or a TCP or TLS timeout; DNS and HTTP timeouts are UNKNOWN) or UNKNOWN. Set before the zero-accuracy flag and not changed by it.
    checks:
      - name: accepted_values
        value: [BLOCKED, OK, DOWN, UNKNOWN]
  - name: blocking_detail
    type: string
    description: Protocol-prefixed label for the reason behind result_state, for example dns.bogon, dns.nxdomain, tcp.rst, tls.timeout, http.451 or http.ok. Failure strings not otherwise classified appear as the lower-cased failure prefixed with the protocol.
  - name: confidence_score
    type: float
    description: Fixed heuristic confidence in result_state, between 0 and 1 (for example 0.90 for a bogon DNS answer or HTTP 451, 0.80 for a TCP reset or a plain http:// connection reset, 0.70 for a successful observation, including an HTTP response with no transport failure, 0.40 to 0.45 for unclassified failures). Not a probability.
  - name: exclusion_reason
    type: string
    description: |
      TD-69 (2026-08-01): nullable. KNOWN_SIGNAL_ROOT_CA marks a Signal
      TLS ssl_unknown_authority row that presents the known-good rotated
      root CA; result_state already reflects the corrected verdict, and
      this keeps the evidence auditable. The TD-68 canary
      (uptime.signal.org) is not recorded here: it is left out of the DNS
      is_answer_bogon test instead (P1B-012(b), 2026-12-16).

      ADR-0017 (2026-11-22): also 'OONI_ZERO_ACCURACY:<rule_id>' when the
      row's measurement meets an adopted rule in
      marts.dim_ooni_zero_accuracy_rules (see ooni_zero_accuracy_rule_id).
      result_state is NOT changed for these rows; is_blocking_signal is
      FALSE. A row that already carries KNOWN_SIGNAL_ROOT_CA keeps that
      value here (34,146 signal 0.2.0 TLS rows on 2026-11-22, all of whose
      measurements also meet SIG-B3/SIG-B4); ooni_zero_accuracy_rule_id is
      still set on those rows, so they are left out of counts with the
      rest of their measurement.
  - name: ooni_zero_accuracy_rule_id
    type: string
    description: |
      ADR-0017 (2026-11-22). The first adopted rule (OONI code order) the
      row's measurement meets, from int.ooni_zero_accuracy_measurements;
      NULL otherwise. Every asset that counts observations filters on
      this column being NULL, numerators and denominators alike: today
      that is marts.fact_ooni_censorship_signals (shared by
      features.protocol_daily_signals and
      marts.fact_protocol_blocking_summary) and
      features.ooni_weekly_signals' direct read. Flagged rows are kept
      here, not deleted, so they stay traceable.
  - name: is_blocking_signal
    type: boolean
    description: TRUE when result_state is BLOCKED and ooni_zero_accuracy_rule_id is NULL; FALSE otherwise. The flag counting assets use for blocked observations.
  - name: int_extracted_at
    type: timestamp
    description: Time this table was built (UTC).

custom_checks:
  - name: rows_match_observations_by_protocol_and_month
    description: TD-194. Counts the groups of protocol and month that are only here or only in the four observation tables, or whose row counts differ; 1 when all are empty. Must stay 0.
    query: |
      WITH here AS (
        SELECT
          IFNULL(protocol, 'none') AS protocol,
          IFNULL(FORMAT_DATE('%Y-%m', measurement_date), 'none') AS month,
          COUNT(*) AS n
        FROM `{{ var.project_id }}.int.ooni_experiment_results`
        GROUP BY 1, 2
      ),
      observations AS (
        SELECT 'dns' AS protocol, measurement_date FROM `{{ var.project_id }}.stg.ooni_dns_observations`
        UNION ALL
        SELECT 'tcp' AS protocol, measurement_date FROM `{{ var.project_id }}.stg.ooni_tcp_observations`
        UNION ALL
        SELECT 'tls' AS protocol, measurement_date FROM `{{ var.project_id }}.stg.ooni_tls_observations`
        UNION ALL
        SELECT 'http' AS protocol, measurement_date FROM `{{ var.project_id }}.stg.ooni_http_observations`
      ),
      source AS (
        SELECT
          protocol,
          IFNULL(FORMAT_DATE('%Y-%m', measurement_date), 'none') AS month,
          COUNT(*) AS n
        FROM observations
        GROUP BY 1, 2
      )
      SELECT COUNTIF(here.n IS DISTINCT FROM source.n) + IF(COUNT(*) = 0, 1, 0)
      FROM here
      FULL OUTER JOIN source USING (protocol, month)
    value: 0
  - name: only_the_configured_country
    description: TD-194. Counts rows of any other country than the one the run is for, or 1 when the table is empty. Must stay 0.
    query: |
      SELECT COUNTIF(country IS DISTINCT FROM '{{ var.iso2 }}') + IF(COUNT(*) = 0, 1, 0)
      FROM `{{ var.project_id }}.int.ooni_experiment_results`
    value: 0
  - name: zero_accuracy_rows_never_blocking
    description: |
      ADR-0017. A row flagged by OONI's zero-accuracy rules must never
      count as a blocking signal. Must stay 0.
    query: |
      SELECT COUNT(*)
      FROM `{{ var.project_id }}.int.ooni_experiment_results`
      WHERE ooni_zero_accuracy_rule_id IS NOT NULL AND is_blocking_signal
    value: 0
@bruin */

WITH dns_source AS (
  SELECT
    *,
    -- TD-68 (2026-08-01): the previous version of this bogon check matched
    -- on the shape of `answer` alone, with no check of `answer_type` and no
    -- exclusion for known-benign infrastructure. That wrongly classified
    -- uptime.signal.org -- Signal's own intentional client-side canary
    -- hostname, which always resolves to loopback as a benign health check
    -- -- as HIGH-confidence DNS interference (confirmed with OONI's
    -- Signal-test author, hellais, 2026-07-30: "the DNS results with IP
    -- 127.0.0.1 are to be considered normal"). It would also have wrongly
    -- flagged a CNAME target that happened to start with fc/fd/fe80 (the
    -- regex ran against `answer` regardless of record type). Restricting to
    -- answer_type IN ('A','AAAA') fixes the CNAME case; excluding the
    -- canary hostname for the signal test fixes the other. Sampled
    -- whatsapp/telegram DNS observations for an analogous fixed/universal
    -- canary before finalizing this exclusion list -- found no such canary
    -- (no single hostname answers bogon on every session the way
    -- uptime.signal.org does). Regex-bogon-shaped rows do exist for both
    -- apps (353 total, live), but structurally unlike a canary: concentrated
    -- on two dates (2024-02-25/26), ~18 distinct real WhatsApp/Telegram edge
    -- hostnames bogoning simultaneously in the same session -- the
    -- whole-session-at-once signature TD-55 already established as real
    -- interference, not an artifact. Correctly left unexcluded.
    (
      answer_type IN ('A', 'AAAA')
      AND REGEXP_CONTAINS(LOWER(COALESCE(answer, '')), r'^(127\.|10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[0-1])\.|0\.0\.0\.0$|::1$|fc|fd|fe80)')
      AND NOT (test_name = 'signal' AND hostname = 'uptime.signal.org')
    ) AS is_answer_bogon
  FROM `{{ var.project_id }}.stg.ooni_dns_observations`
),

dns AS (
  SELECT
    observation_id,
    measurement_id,
    country,
    probe_asn,
    probe_network_name,
    test_name,
    test_version,
    target,
    measurement_start_time,
    measurement_date,
    'dns' AS protocol,
    hostname AS observation_target,
    answer AS endpoint_ip,
    CAST(NULL AS INT64) AS endpoint_port,
    dns_failure AS failure_reason,
    -- TD-55 (2026-07-06): 'dns_bogon_error' is the probe engine's OWN
    -- bogon verdict -- it detected bogon answers, discarded them, and
    -- reported only this failure string (verified in raw JSON: answers is
    -- null on every such row, so the answer-field regex below can never
    -- fire). Live evidence established these are real interference
    -- signatures, not artifacts: all 9,046 rows are dnscheck bootstrap
    -- lookups of public DoH/DoT resolver hostnames where EVERY resolver
    -- domain in the session bogoned at once (4,523/4,523 measurements,
    -- zero mixed) while messaging apps' DNS on the same network-days
    -- resolved normally (whatsapp 24,553 OK vs 2 DOWN) -- the selective
    -- anti-encrypted-DNS enforcement signature, exactly what dnscheck
    -- exists to detect. Kept as a distinct blocking_detail
    -- ('dns.bogon_probe_reported' vs the regex path's 'dns.bogon') to
    -- preserve verdict provenance; downstream counts both. Untouched by
    -- TD-68 -- a different signal, not the answer-regex path.
    CASE
      WHEN is_answer_bogon THEN 'BLOCKED'
      WHEN LOWER(COALESCE(dns_failure, '')) = 'dns_bogon_error' THEN 'BLOCKED'
      WHEN LOWER(COALESCE(dns_failure, '')) IN ('nxdomain', 'dns_nxdomain_error') THEN 'DOWN'
      WHEN dns_failure IS NOT NULL THEN 'UNKNOWN'
      WHEN answer IS NOT NULL THEN 'OK'
      ELSE 'UNKNOWN'
    END AS result_state,
    CASE
      WHEN is_answer_bogon THEN 'dns.bogon'
      WHEN LOWER(COALESCE(dns_failure, '')) = 'dns_bogon_error' THEN 'dns.bogon_probe_reported'
      WHEN LOWER(COALESCE(dns_failure, '')) IN ('nxdomain', 'dns_nxdomain_error') THEN 'dns.nxdomain'
      WHEN dns_failure IS NOT NULL THEN CONCAT('dns.', LOWER(dns_failure))
      WHEN answer IS NOT NULL THEN 'dns.ok'
      ELSE 'dns.no_answer'
    END AS blocking_detail,
    CASE
      WHEN is_answer_bogon THEN 0.90
      -- Probe-engine bogon verdict: same strength as the regex path.
      WHEN LOWER(COALESCE(dns_failure, '')) = 'dns_bogon_error' THEN 0.90
      WHEN answer IS NOT NULL THEN 0.70
      ELSE 0.40
    END AS confidence_score,
    CAST(NULL AS STRING) AS exclusion_reason
  FROM dns_source
),

tcp_source AS (
  SELECT
    t.*,
    -- TD-80 (2026-08-15): per-failure-mode result_state/blocking_detail/
    -- confidence, from marts.dim_tcp_failure_evidence -- NULL when
    -- tcp_failure is NULL (a success, handled separately below) or when
    -- tcp_failure is a string not present in that table (an unmapped/
    -- future failure mode, which must default to UNKNOWN/0.45, never
    -- inherit an elevated tier -- see the COALESCE/fallback arms below,
    -- not this join). Same join shape as tls_source's join to
    -- marts.dim_tls_failure_evidence below.
    dim.result_state AS tcp_failure_result_state,
    dim.blocking_detail AS tcp_failure_blocking_detail,
    dim.confidence_score AS tcp_failure_confidence_score
  FROM `{{ var.project_id }}.stg.ooni_tcp_observations` AS t
  LEFT JOIN `{{ var.project_id }}.marts.dim_tcp_failure_evidence` AS dim
    ON dim.tcp_failure = t.tcp_failure
),

tcp AS (
  SELECT
    observation_id,
    measurement_id,
    country,
    probe_asn,
    probe_network_name,
    test_name,
    test_version,
    target,
    measurement_start_time,
    measurement_date,
    'tcp' AS protocol,
    ip_address AS observation_target,
    ip_address AS endpoint_ip,
    port AS endpoint_port,
    tcp_failure AS failure_reason,
    -- TD-80 (2026-08-15): result_state now sourced from
    -- marts.dim_tcp_failure_evidence rather than an inline
    -- LIKE '%timeout%' substring match, which missed the literal OONI
    -- failure string 'timed_out' (16 live rows, previously misclassified
    -- UNKNOWN instead of DOWN). The reset arm stays ahead of the dim
    -- lookup, unchanged -- confirmed dead code (0 live matches) but left
    -- in place, not removed (see dim_tcp_failure_evidence.sql's header).
    CASE
      WHEN connect_success IS TRUE THEN 'OK'
      WHEN LOWER(COALESCE(tcp_failure, '')) LIKE '%reset%' THEN 'BLOCKED'
      WHEN tcp_failure_result_state IS NOT NULL THEN tcp_failure_result_state
      WHEN tcp_failure IS NOT NULL THEN 'UNKNOWN'
      ELSE 'UNKNOWN'
    END AS result_state,
    CASE
      WHEN connect_success IS TRUE THEN 'tcp.ok'
      WHEN LOWER(COALESCE(tcp_failure, '')) LIKE '%reset%' THEN 'tcp.rst'
      WHEN tcp_failure_blocking_detail IS NOT NULL THEN tcp_failure_blocking_detail
      WHEN tcp_failure IS NOT NULL THEN CONCAT('tcp.', LOWER(tcp_failure))
      ELSE 'tcp.unknown'
    END AS blocking_detail,
    CASE
      WHEN LOWER(COALESCE(tcp_failure, '')) LIKE '%reset%' THEN 0.80
      WHEN connect_success IS TRUE THEN 0.70
      ELSE COALESCE(tcp_failure_confidence_score, 0.45)
    END AS confidence_score,
    CAST(NULL AS STRING) AS exclusion_reason
  FROM tcp_source
),

tls_source AS (
  SELECT
    t.*,
    -- TD-71 (2026-08-01): per-failure-mode confidence weight, from
    -- marts.dim_tls_failure_evidence -- NULL when tls_failure is NULL
    -- (a success, handled separately below) or when tls_failure is a
    -- string not present in that table (an unmapped/future failure mode,
    -- which falls back to 0.45 -- the LOW tier in dim_censorship_confidence,
    -- and never above the tiers reviewed in the dimension table, though
    -- above generic_timeout_error's 0.40 -- see the COALESCE in the
    -- confidence_score CASE below, not this join).
    dim.standalone_confidence AS tls_failure_standalone_confidence,
    -- TD-72 item (d) / TD-69 (2026-08-01): Signal rotated its TLS root CA
    -- in 2022 (old "TextSecure"/Open Whisper Systems root -> new "Signal
    -- Messenger, LLC" root). Older OONI probe versions have broken
    -- certificate-verification logic against the new root and report
    -- ssl_unknown_authority against Signal's real, legitimate backend
    -- servers -- a known, expected client-side artifact, confirmed
    -- directly with OONI's Signal-test author (hellais, 2026-07-30), who
    -- pointed at oonipipeline's own SignalTransformer
    -- (oonipipeline/src/oonipipeline/transforms/nettests/signal.py) as the
    -- reference implementation. That file's two-certificate PEM trust
    -- store was fetched directly from ooni/data's main branch (not
    -- retyped) and its fingerprints independently re-derived here via
    -- SHA-256 over the DER bytes -- both matched byte-for-byte against the
    -- live June 25 2024 flagged measurement's presented certificate before
    -- this was written. Correction made during this same fix, before
    -- shipping: the originally-assumed "before" state (these rows classify
    -- BLOCKED, per `WHEN handshake_success IS FALSE THEN 'BLOCKED'`) does
    -- not hold against this table's actual data -- `handshake_success` was
    -- NULL for every row here at the time, not just Signal's (TD-72, fixed
    -- 2026-08-01 -- see stg.ooni_tls_observations.sql; handshake_success
    -- now derives from `tls_failure IS NULL` instead of the wrong
    -- `$.status.*` path). These rows' real prior result_state was
    -- 'UNKNOWN', not 'BLOCKED'. This fix still correctly moves them to
    -- 'OK', which remains the right verdict -- Signal's real backend,
    -- reachable -- just under a corrected description of what it fixes.
    EXISTS (
      SELECT 1
      FROM UNNEST(peer_certificate_sha256s) AS fp
      WHERE fp IN (
        -- Old root ("TextSecure", Open Whisper Systems), expired
        -- 2023-03-23 -- already expired before this project's OONI
        -- ingestion window starts (2023-06-01), included for completeness.
        '098fd5403f63fef89fba4cb4b98135ca2e73dc42c0ed03a377e8383f2d1fe9ea',
        -- New root ("Signal Messenger, LLC"), issued 2022-01-26.
        'ddb0f92bb95c8d6fd202ea6e8cc5ccd182b544f8cd696f47d580659ddc9df65a'
      )
    ) AS presents_known_signal_root_ca
  FROM `{{ var.project_id }}.stg.ooni_tls_observations` AS t
  LEFT JOIN `{{ var.project_id }}.marts.dim_tls_failure_evidence` AS dim
    ON dim.tls_failure = t.tls_failure
),

tls AS (
  SELECT
    observation_id,
    measurement_id,
    country,
    probe_asn,
    probe_network_name,
    test_name,
    test_version,
    target,
    measurement_start_time,
    measurement_date,
    'tls' AS protocol,
    COALESCE(server_name, ip_address) AS observation_target,
    ip_address AS endpoint_ip,
    port AS endpoint_port,
    tls_failure AS failure_reason,
    -- All three cert-match arms below (result_state, blocking_detail,
    -- confidence_score) are gated on tls_failure = 'ssl_unknown_authority'
    -- specifically, NOT on the broader `test_name = 'signal' AND
    -- presents_known_signal_root_ca` this fix originally used. Caught in a
    -- third review pass, after the exclusion_reason gate fix above: the
    -- broader condition also matched ~166K rows with tls_failure IS NULL
    -- (already-successful handshakes -- TD-72's bug, not this one's, and
    -- flipping them here would have silently done half of TD-72's job for
    -- `signal` only, leaving whatsapp/telegram/psiphon's equally-affected
    -- successful rows still misclassified UNKNOWN -- an inconsistency
    -- across apps this fix never intended to create) and, separately,
    -- would have taken priority over the connection_reset/timeout arms
    -- below for any row that happened to present a recognized cert AND
    -- fail for an unrelated reason, masking a real interference signal.
    -- Narrowing to the exact confirmed artifact (ssl_unknown_authority)
    -- fixes both: TD-72 stayed unfixed and uniform across all four apps
    -- at the time, and reset/timeout rows keep falling through to their
    -- real verdicts regardless of which certificate they presented.
    -- (Corrected 2026-12-16, P1B-012(a): TD-72 was then fixed below --
    -- `WHEN handshake_success IS TRUE THEN 'OK'` -- so those ~166K rows,
    -- and every app's successful handshakes, are now OK / tls.ok; no
    -- tls.unknown rows remain.)
    -- TD-72 (2026-08-01): handshake_success now genuinely reflects success
    -- (tls_failure IS NULL, fixed at the staging layer). Deliberately NOT
    -- restoring a `WHEN handshake_success IS FALSE THEN 'BLOCKED'` arm here
    -- -- that arm existed before this fix but was permanently dead code
    -- (handshake_success was always NULL), so it never actually ran; had it
    -- been left in place, turning handshake_success on would have made it
    -- fire for real for the first time, silently reclassifying every
    -- TLS failure mode not already caught by the reset/timeout/cert-
    -- exclusion arms above (ssl_invalid_hostname, connection_aborted,
    -- eof_error, etc.) from 'UNKNOWN' to 'BLOCKED' -- a real classification
    -- change with no review behind it, and squarely TD-71's still-open
    -- question (per-failure-mode confidence/verdict), not this fix's. Any
    -- row with a failure the earlier arms don't name still falls through
    -- to the explicit `tls_failure IS NOT NULL THEN 'UNKNOWN'` arm below,
    -- byte-for-byte the same behavior as before this fix -- this CASE only
    -- changes what happens to rows where tls_failure IS NULL (genuine
    -- successes), which is the entire scope of TD-72.
    CASE
      WHEN handshake_success IS TRUE THEN 'OK'
      WHEN LOWER(COALESCE(tls_failure, '')) LIKE '%reset%' THEN 'BLOCKED'
      WHEN LOWER(COALESCE(tls_failure, '')) LIKE '%timeout%' THEN 'DOWN'
      WHEN tls_failure = 'ssl_unknown_authority' AND test_name = 'signal' AND presents_known_signal_root_ca THEN 'OK'
      WHEN tls_failure IS NOT NULL THEN 'UNKNOWN'
      ELSE 'UNKNOWN'
    END AS result_state,
    -- Deliberately reused 'tls.ok' rather than a new label here (not
    -- 'tls.known_signal_root_ca') -- features.protocol_daily_signals'
    -- tls_handshake_failure_events counter is `STARTS_WITH(blocking_detail,
    -- 'tls.') AND blocking_detail NOT IN ('tls.ok', 'tls.rst')`, which would
    -- have silently miscounted a new label as a failure event despite
    -- result_state = 'OK'. exclusion_reason below carries the distinct
    -- provenance instead; tls_failure ('ssl_unknown_authority') stays
    -- visible unchanged in failure_reason.
    CASE
      WHEN handshake_success IS TRUE THEN 'tls.ok'
      WHEN LOWER(COALESCE(tls_failure, '')) LIKE '%reset%' THEN 'tls.rst'
      WHEN LOWER(COALESCE(tls_failure, '')) LIKE '%timeout%' THEN 'tls.timeout'
      WHEN tls_failure = 'ssl_unknown_authority' AND test_name = 'signal' AND presents_known_signal_root_ca THEN 'tls.ok'
      WHEN tls_failure IS NOT NULL THEN CONCAT('tls.', LOWER(tls_failure))
      ELSE 'tls.unknown'
    END AS blocking_detail,
    -- Same reasoning as result_state above: no `handshake_success IS FALSE
    -- THEN 0.75` arm here either. That arm predates this fix and was
    -- likewise permanently dead (handshake_success was always NULL); had
    -- it come alive alongside this fix, every non-reset/timeout/cert-
    -- exclusion failure row's confidence_score would have jumped from 0.45
    -- to 0.75 with no per-failure-mode review behind that specific number
    -- -- that used to be TD-71's question; it is now answered below, via
    -- marts.dim_tls_failure_evidence, not by resurrecting this flat arm.
    -- TD-71 (2026-08-01): per-failure-mode confidence, replacing the flat
    -- `ELSE 0.45` that collapsed every TLS failure mode (ssl_invalid_
    -- hostname, connection_aborted, eof_error, etc.) to the same score
    -- regardless of evidentiary weight. tls_failure_standalone_confidence
    -- comes from tls_source's join to marts.dim_tls_failure_evidence
    -- (joined there, not inlined here, so this file has exactly one
    -- source of per-failure-mode confidence literals -- the keep-in-sync
    -- trap TD-57 already tracks for this project's SQL generally). The
    -- final `COALESCE(..., 0.45)` is the required default-low allowlist:
    -- any tls_failure string not present in that dimension table --
    -- including one OONI introduces after this was written -- silently
    -- takes the pre-fix floor, never an elevated tier it was never
    -- reviewed for. NOTE: this only changes confidence_score for
    -- connection_reset (0.45 -> 0.60) and generic_timeout_error
    -- (0.45 -> 0.40) among failure modes with an existing dedicated
    -- result_state arm above -- and connection_reset rows are also
    -- `is_blocking_signal = TRUE`, so this also raises
    -- confidence_weighted_interference/signal_rate in
    -- features.protocol_daily_signals on any day with a TLS reset
    -- (verified, before/after, against the Finance Bill 2024 window --
    -- see decision-log.md's 2026-08-01 entry for the measured effect,
    -- deliberately not asserted here to be zero). ssl_invalid_certificate
    -- and ssl_unknown_authority (the residual, non-cert-exclusion-matched
    -- rows) are deliberately still mapped to 0.45 in the dimension table
    -- itself, not elevated -- the corroboration signal that would justify
    -- raising them (agreement with OONI's own fastpath anomaly/
    -- blocking_general scores, or a control-vantage measurement) does not
    -- exist in CLIO's ingested raw measurement JSON, confirmed live before
    -- shipping this fix, not assumed. (Clarified 2026-12-16, P1B-005: the
    -- raw test_keys of the messaging tests do carry the probe's own
    -- blocking fields, e.g. telegram_tcp_blocking, which CLIO reads in
    -- stg.ooni_measurement_summary; those are the probe's verdict, not the
    -- independent corroboration meant here.)
    CASE
      WHEN tls_failure = 'ssl_unknown_authority' AND test_name = 'signal' AND presents_known_signal_root_ca THEN 0.70
      WHEN handshake_success IS TRUE THEN 0.70
      ELSE COALESCE(tls_failure_standalone_confidence, 0.45)
    END AS confidence_score,
    -- Gated identically to the three arms above (tls_failure =
    -- 'ssl_unknown_authority' AND test_name = 'signal' AND
    -- presents_known_signal_root_ca) -- three review passes got this gate
    -- to its final shape, not one. Pass 1: gating on handshake_success IS
    -- FALSE (matching this CTE's other BLOCKED-arm convention) looked
    -- right but was checked against live data before shipping and found
    -- to always evaluate false, because `handshake_success` is NULL for
    -- 100% of rows in this table, for every test_name -- a separate,
    -- larger, pre-existing bug, logged as TD-72, not fixed here. Pass 2:
    -- gating on `tls_failure IS NOT NULL` fixed that, but was still too
    -- broad -- it also caught the connection_reset/timeout arms' rows if
    -- they happened to present a recognized cert, which would have masked
    -- a real interference signal, and disagreed with the (correctly
    -- narrower) result_state/blocking_detail/confidence_score arms above,
    -- which by then had already been tightened. Pass 3 (this one): exact
    -- match to `tls_failure = 'ssl_unknown_authority'`, so this column's
    -- population always agrees with why the other three columns actually
    -- changed value -- exactly 34,146 rows, the ones whose raw tls_failure
    -- would otherwise have left them at 'UNKNOWN' (not 'BLOCKED' -- TD-69's
    -- original framing that these were BLOCKED was itself wrong, corrected
    -- once TD-72 was found). Deliberately excludes the further ~166K
    -- already-tls_failure-IS-NULL rows that also present a recognized
    -- Signal cert -- those were never a false-BLOCKED (or false-UNKNOWN)
    -- signal this fix set out to correct; they were TD-72's bug, not
    -- TD-69's. (Corrected 2026-12-16, P1B-012(a): TD-72's fix, the
    -- `handshake_success IS TRUE` arms above, now makes them OK / tls.ok
    -- with every other app's successful handshakes; this column stays
    -- NULL for them.)
    CASE
      WHEN tls_failure = 'ssl_unknown_authority' AND test_name = 'signal' AND presents_known_signal_root_ca
        THEN 'KNOWN_SIGNAL_ROOT_CA'
      ELSE NULL
    END AS exclusion_reason
  FROM tls_source
),

http AS (
  SELECT
    observation_id,
    measurement_id,
    country,
    probe_asn,
    probe_network_name,
    test_name,
    test_version,
    target,
    measurement_start_time,
    measurement_date,
    'http' AS protocol,
    COALESCE(url, target) AS observation_target,
    CAST(NULL AS STRING) AS endpoint_ip,
    CAST(NULL AS INT64) AS endpoint_port,
    http_failure AS failure_reason,
    -- TD-186 / P1B-007 (2026-12-16): an HTTP response with a status code
    -- and no transport failure is OK, whatever the status (other than
    -- 451). This follows OONI's own scorers, which count a request with
    -- no `failure` as a success regardless of its status code (e.g.
    -- ooni/backend fastpath/fastpath/core.py:649-650 at 27f2b28). Before
    -- this date such rows were UNKNOWN at 0.40, but they are the normal
    -- answers of these endpoints: Telegram's DC endpoints answer 404,
    -- web.whatsapp.com 400, Signal 403/404/503. Through unknown_rate ->
    -- high_unknown_flag they had pinned HTTP's regime confidence to LOW
    -- (the same effect TD-72 fixed for TLS). The code keeps its
    -- status-specific label (http.status_404 etc.) rather than 'http.ok',
    -- so the status stays traceable; features.protocol_daily_signals'
    -- http_error_events therefore still counts these responses, as before.
    -- TD-186 / P1B-008 (2026-12-16): a connection reset on a plain
    -- http:// request is BLOCKED, with the TCP reset arm's confidence
    -- (0.80), as TCP and TLS resets already are. A plain-HTTP request has
    -- no TLS layer, so this is the only place its reset is recorded (1,736
    -- rows on 2026-12-16: Telegram 1,722, WhatsApp 14; before, UNKNOWN at
    -- 0.40). A reset on an https:// request stays UNKNOWN: the same reset
    -- is normally already counted at the TLS layer, and counting it here
    -- as well would count it twice (about 21 https resets with no TLS
    -- reset in the same measurement stay uncounted, accepted). The code
    -- keeps the existing failure label (http.connection_reset). The URL
    -- test reads COALESCE(url, target),
    -- the same expression as observation_target.
    -- Arm order: 451 first (BLOCKED), then 2xx/3xx (unchanged), then a
    -- plain-HTTP connection reset (BLOCKED), then any other transport
    -- failure (UNKNOWN, unchanged), then any other status with no failure
    -- (OK).
    CASE
      WHEN status_code = 451 THEN 'BLOCKED'
      WHEN status_code BETWEEN 200 AND 399 THEN 'OK'
      WHEN http_failure = 'connection_reset' AND STARTS_WITH(LOWER(COALESCE(url, target)), 'http://') THEN 'BLOCKED'
      WHEN http_failure IS NOT NULL THEN 'UNKNOWN'
      WHEN status_code IS NOT NULL THEN 'OK'
      ELSE 'UNKNOWN'
    END AS result_state,
    CASE
      WHEN status_code = 451 THEN 'http.451'
      WHEN status_code BETWEEN 200 AND 399 THEN 'http.ok'
      WHEN http_failure = 'connection_reset' AND STARTS_WITH(LOWER(COALESCE(url, target)), 'http://') THEN 'http.connection_reset'
      WHEN http_failure IS NOT NULL THEN CONCAT('http.', LOWER(http_failure))
      WHEN status_code IS NOT NULL THEN CONCAT('http.status_', CAST(status_code AS STRING))
      ELSE 'http.unknown'
    END AS blocking_detail,
    CASE
      WHEN status_code = 451 THEN 0.90
      WHEN status_code BETWEEN 200 AND 399 THEN 0.70
      WHEN http_failure = 'connection_reset' AND STARTS_WITH(LOWER(COALESCE(url, target)), 'http://') THEN 0.80
      WHEN http_failure IS NOT NULL THEN 0.40
      WHEN status_code IS NOT NULL THEN 0.70
      ELSE 0.40
    END AS confidence_score,
    CAST(NULL AS STRING) AS exclusion_reason
  FROM `{{ var.project_id }}.stg.ooni_http_observations`
),

unioned AS (
  SELECT * FROM dns
  UNION ALL
  SELECT * FROM tcp
  UNION ALL
  SELECT * FROM tls
  UNION ALL
  SELECT * FROM http
)

-- ADR-0017 (2026-11-22): rows whose measurement OONI's current scoring
-- code gives zero accuracy are kept and flagged, never deleted. Their
-- result_state is left as computed above; is_blocking_signal is forced
-- FALSE, and an existing exclusion_reason (KNOWN_SIGNAL_ROOT_CA) wins over
-- the new one. See the exclusion_reason / ooni_zero_accuracy_rule_id
-- column descriptions in this file's header.
SELECT
  TO_HEX(MD5(CONCAT(u.observation_id, '|', u.result_state, '|', u.blocking_detail))) AS experiment_result_id,
  u.* EXCEPT (exclusion_reason),
  COALESCE(
    u.exclusion_reason,
    CONCAT('OONI_ZERO_ACCURACY:', za.ooni_zero_accuracy_rule_id)
  ) AS exclusion_reason,
  za.ooni_zero_accuracy_rule_id,
  u.result_state = 'BLOCKED' AND za.ooni_zero_accuracy_rule_id IS NULL AS is_blocking_signal,
  CURRENT_TIMESTAMP() AS int_extracted_at
FROM unioned AS u
LEFT JOIN `{{ var.project_id }}.int.ooni_zero_accuracy_measurements` AS za
  ON za.measurement_id = u.measurement_id;

