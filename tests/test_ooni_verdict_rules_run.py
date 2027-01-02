"""The verdict rules, run for real on made-up records (TD-194).

Every other offline test of these two files reads their text. These run their
SQL (tests/bigquery_on_duckdb.py) and compare the answers with the rules as
they are written down. The expected values were taken from the sources named
beside each group, not from running the SQL:

  header  int.ooni_measurement_verdicts_candidate.sql: description and notes
  columns the column descriptions of the published verdict table and of
          int.ooni_experiment_results.sql
  page    streamlit/pages/methodology_statistical_guardrails.py
  ADR     docs/02-architecture/adr/0017-ooni-zero-accuracy-rules-both-levels.md

Not run here: the SQL that decides which records a zero-accuracy rule sets
aside. It takes the first rule with ARRAY_AGG(... LIMIT 1), and DuckDB has no
LIMIT inside ARRAY_AGG. tests/test_ooni_zero_accuracy_rules.py has its live
tests. Here its result is a made-up table.

(Those two tables aren't named in full on purpose: the check-coverage page
counts a table as tested when a test file names it.)

All records are made up: documentation addresses and network numbers. The bogus
DNS answers are private addresses, because that is what makes them bogus.
"""

import pytest

from bigquery_on_duckdb import (
    build,
    connect,
    make_table,
    need_duckdb_and_sqlglot,
    rows_by,
)

need_duckdb_and_sqlglot()

CANDIDATE = "intermediate/int.ooni_measurement_verdicts_candidate.sql"
RESULTS = "intermediate/int.ooni_experiment_results.sql"

ZERO_ACCURACY_COLUMNS = {"measurement_id": "VARCHAR", "ooni_zero_accuracy_rule_id": "VARCHAR"}

COMMON = {
    "measurement_id": "VARCHAR",
    "test_name": "VARCHAR",
    "test_version": "VARCHAR",
    "probe_asn": "BIGINT",
    "probe_network_name": "VARCHAR",
    "country": "VARCHAR",
    "measurement_date": "DATE",
    "measurement_start_time": "TIMESTAMPTZ",
}
MADE_UP = {
    "probe_asn": 64496,
    "probe_network_name": "Example Network",
    "country": "XX",
    "measurement_date": "2024-11-05",
    "measurement_start_time": "2024-11-05 10:00:00+00",
}


def plain(cases):
    """The cases without pytest's own wrapping (an expected failure has one)."""
    return [getattr(case, "values", case) for case in cases]


def ids(cases):
    return [case[0] for case in plain(cases)]


# --- one verdict per measurement -------------------------------------------

SUMMARY_COLUMNS = {
    **COMMON,
    "measurement_failure": "VARCHAR",
    "wc_blocking": "VARCHAR",
    "wc_control_failure": "VARCHAR",
    "signal_backend_status": "VARCHAR",
    "signal_legacy_endpoint_nxdomain_only": "BOOLEAN",
    "whatsapp_endpoints_status": "VARCHAR",
    "whatsapp_web_status": "VARCHAR",
    "registration_server_status": "VARCHAR",
    "whatsapp_endpoints_blocked_count": "BIGINT",
    "whatsapp_endpoints_dns_inconsistent_count": "BIGINT",
    "whatsapp_web_accessible": "BOOLEAN",
    "whatsapp_registration_accessible": "BOOLEAN",
    "telegram_tcp_blocking": "BOOLEAN",
    "telegram_http_blocking": "BOOLEAN",
    "telegram_web_status": "VARCHAR",
    "facebook_dns_blocking": "BOOLEAN",
    "facebook_tcp_blocking": "BOOLEAN",
    "psiphon_failure": "VARCHAR",
    "dnscheck_bootstrap_failure": "VARCHAR",
}

TELEGRAM = {"test_name": "telegram", "test_version": "0.3.1"}
TELEGRAM_FINE = {
    **TELEGRAM,
    "telegram_tcp_blocking": False,
    "telegram_http_blocking": False,
    "telegram_web_status": "ok",
}
WHATSAPP = {"test_name": "whatsapp", "test_version": "0.11.0"}
WHATSAPP_FINE = {
    **WHATSAPP,
    "whatsapp_endpoints_status": "ok",
    "whatsapp_web_status": "ok",
    "registration_server_status": "ok",
    "whatsapp_endpoints_blocked_count": 0,
    "whatsapp_endpoints_dns_inconsistent_count": 0,
    "whatsapp_web_accessible": True,
    "whatsapp_registration_accessible": True,
}
SIGNAL = {"test_name": "signal", "test_version": "0.2.5"}
SIGNAL_FINE = {**SIGNAL, "signal_backend_status": "ok"}
SIGNAL_BLOCKED = {**SIGNAL, "signal_backend_status": "blocked"}
PSIPHON = {"test_name": "psiphon", "test_version": "0.6.0"}
DNSCHECK = {"test_name": "dnscheck", "test_version": "0.9.2"}
TOR = {"test_name": "tor", "test_version": "0.4.0"}

SCORED = "SCORED"
OONI_ZERO = "DISCARDED_OONI_ZERO_ACCURACY"
BAD_VERSION = "DISCARDED_BAD_PROBE_VERSION"
UNKNOWN_VERSION = "UNKNOWN_VERSION"

BEFORE = "2023-11-06 15:59:59+00"
EXACTLY = "2023-11-06 16:00:00+00"
AFTER = "2023-11-06 16:00:01+00"


def at(version, time, status="blocked"):
    return {
        "test_name": "signal",
        "test_version": version,
        "signal_backend_status": status,
        "measurement_start_time": time,
        "measurement_date": time[:10],
    }


# (name, record, expected ooni_verdict, expected probe_accuracy_gate)
MEASUREMENTS = [
    # Telegram. page: "CLIO flags a test when Telegram's website failed, or when all
    # connections or all web requests to its servers failed."
    ("telegram-fine", TELEGRAM_FINE, "OK", SCORED),
    ("telegram-only-connections-failed", {**TELEGRAM_FINE, "telegram_tcp_blocking": True}, "ANOMALOUS", SCORED),
    ("telegram-only-web-requests-failed", {**TELEGRAM_FINE, "telegram_http_blocking": True}, "ANOMALOUS", SCORED),
    ("telegram-only-website-failed", {**TELEGRAM_FINE, "telegram_web_status": "blocked"}, "ANOMALOUS", SCORED),
    # header: an arm gives no verdict when its test's own fields are all empty, and only then.
    ("telegram-every-field-empty", TELEGRAM, None, SCORED),
    ("telegram-only-connections-known", {**TELEGRAM, "telegram_tcp_blocking": False}, "OK", SCORED),
    ("telegram-only-web-requests-known", {**TELEGRAM, "telegram_http_blocking": False}, "OK", SCORED),
    ("telegram-only-website-known", {**TELEGRAM, "telegram_web_status": "ok"}, "OK", SCORED),
    # WhatsApp. header, TD-105 and TD-126: flagged by the endpoints' status, or by a failed
    # request to the website or to the registration server.
    ("whatsapp-fine", WHATSAPP_FINE, "OK", SCORED),
    ("whatsapp-only-endpoints-blocked", {**WHATSAPP_FINE, "whatsapp_endpoints_status": "blocked"}, "ANOMALOUS", SCORED),
    ("whatsapp-only-website-unreachable", {**WHATSAPP_FINE, "whatsapp_web_accessible": False}, "ANOMALOUS", SCORED),
    (
        "whatsapp-only-registration-unreachable",
        {**WHATSAPP_FINE, "whatsapp_registration_accessible": False},
        "ANOMALOUS",
        SCORED,
    ),
    # header, TD-105 and TD-126: what the probe says about these itself isn't used.
    ("whatsapp-probe-says-website-blocked", {**WHATSAPP_FINE, "whatsapp_web_status": "blocked"}, "OK", SCORED),
    (
        "whatsapp-probe-says-registration-blocked",
        {**WHATSAPP_FINE, "registration_server_status": "blocked"},
        "OK",
        SCORED,
    ),
    ("whatsapp-some-endpoints-blocked", {**WHATSAPP_FINE, "whatsapp_endpoints_blocked_count": 3}, "OK", SCORED),
    (
        "whatsapp-some-endpoints-dns-inconsistent",
        {**WHATSAPP_FINE, "whatsapp_endpoints_dns_inconsistent_count": 3},
        "OK",
        SCORED,
    ),
    # notes: "the NULL case ... must NOT count as blocked".
    (
        "whatsapp-no-website-or-registration-request",
        {**WHATSAPP_FINE, "whatsapp_web_accessible": None, "whatsapp_registration_accessible": None},
        "OK",
        SCORED,
    ),
    ("whatsapp-every-field-empty", WHATSAPP, None, SCORED),
    ("whatsapp-only-endpoints-known", {**WHATSAPP, "whatsapp_endpoints_status": "ok"}, "OK", SCORED),
    ("whatsapp-only-website-known", {**WHATSAPP, "whatsapp_web_status": "ok"}, "OK", SCORED),
    ("whatsapp-only-registration-known", {**WHATSAPP, "registration_server_status": "ok"}, "OK", SCORED),
    # Signal. header: a backend status that is neither 'ok' nor 'blocked' gives no verdict.
    ("signal-fine", SIGNAL_FINE, "OK", SCORED),
    ("signal-blocked", SIGNAL_BLOCKED, "ANOMALOUS", SCORED),
    ("signal-every-field-empty", SIGNAL, None, SCORED),
    ("signal-unknown-status", {**SIGNAL, "signal_backend_status": "something else"}, None, SCORED),
    # columns, signal_legacy_endpoint_nxdomain_only: "Such measurements get ooni_verdict FAILED."
    ("signal-only-old-hostnames-missing", {**SIGNAL_BLOCKED, "signal_legacy_endpoint_nxdomain_only": True}, "FAILED", SCORED),
    # page and ADR: 0.2.2 and 0.2.3 are left out if they started after 6 November 2023, 16:00 UTC.
    ("signal-0.2.2-one-second-before", at("0.2.2", BEFORE), "ANOMALOUS", SCORED),
    ("signal-0.2.2-exactly-at", at("0.2.2", EXACTLY), "ANOMALOUS", SCORED),
    ("signal-0.2.2-one-second-after", at("0.2.2", AFTER), None, BAD_VERSION),
    ("signal-0.2.3-one-second-before", at("0.2.3", BEFORE), "ANOMALOUS", SCORED),
    ("signal-0.2.3-exactly-at", at("0.2.3", EXACTLY), "ANOMALOUS", SCORED),
    ("signal-0.2.3-one-second-after", at("0.2.3", AFTER), None, BAD_VERSION),
    # notes: "The condition must not read signal_backend_status".
    ("signal-0.2.2-ok-after", at("0.2.2", AFTER, "ok"), None, BAD_VERSION),
    ("signal-0.2.3-ok-after", at("0.2.3", AFTER, "ok"), None, BAD_VERSION),
    ("signal-0.2.5-after", at("0.2.5", AFTER), "ANOMALOUS", SCORED),
    # dim_ooni_probe_version_accuracy: signal 0.2.0 is bad as a whole; telegram's 0.2.0 is another test.
    ("signal-0.2.0-known-bad", at("0.2.0", BEFORE, "ok"), None, BAD_VERSION),
    ("telegram-0.2.0-is-not-signal's", {**TELEGRAM_FINE, "test_version": "0.2.0"}, "OK", SCORED),
    # header, P1A-007: an unknown version is labelled, and still given a verdict.
    ("signal-unknown-version", {**SIGNAL_BLOCKED, "test_version": "9.9.9"}, "ANOMALOUS", UNKNOWN_VERSION),
    (
        "whatsapp-0.2.3-after-is-not-signal's",
        {**WHATSAPP_FINE, "test_version": "0.2.3", "measurement_start_time": AFTER},
        "OK",
        UNKNOWN_VERSION,
    ),
    # Psiphon. page: "CLIO records a failed Psiphon bootstrap as FAILED".
    ("psiphon-fine", PSIPHON, "OK", SCORED),
    ("psiphon-failed", {**PSIPHON, "psiphon_failure": "generic_timeout_error"}, "FAILED", SCORED),
    # dnscheck. columns: dns_bogon_error is ANOMALOUS, "any other non-NULL value makes ooni_verdict FAILED".
    ("dnscheck-fine", DNSCHECK, "OK", SCORED),
    ("dnscheck-bogus-answers", {**DNSCHECK, "dnscheck_bootstrap_failure": "dns_bogon_error"}, "ANOMALOUS", SCORED),
    ("dnscheck-no-such-name", {**DNSCHECK, "dnscheck_bootstrap_failure": "dns_nxdomain_error"}, "FAILED", SCORED),
    ("dnscheck-timeout", {**DNSCHECK, "dnscheck_bootstrap_failure": "generic_timeout_error"}, "FAILED", SCORED),
    # tor. columns: NOT_IMPLEMENTED, no verdict.
    ("tor", TOR, None, SCORED),
    # The last step. columns: a failure field gives FAILED, and FAILED comes before ANOMALOUS.
    ("any-test-measurement-failed", {**TELEGRAM_FINE, "measurement_failure": "x"}, "FAILED", SCORED),
    ("failed-comes-before-anomalous", {**SIGNAL_BLOCKED, "measurement_failure": "x"}, "FAILED", SCORED),
    (
        "web-control-failed",
        {"test_name": "web_connectivity", "wc_blocking": "false", "wc_control_failure": "x"},
        "FAILED",
        UNKNOWN_VERSION,
    ),
    # ADR: a measurement under a zero-accuracy rule gets no verdict, whatever the probe said.
    ("zero-accuracy-signal-blocked", SIGNAL_BLOCKED, None, OONI_ZERO),
    ("zero-accuracy-telegram-fine", TELEGRAM_FINE, None, OONI_ZERO),
    ("zero-accuracy-psiphon-failed", {**PSIPHON, "psiphon_failure": "x"}, None, OONI_ZERO),
    # header: "OONI's CURRENT zero-accuracy rules now come first".
    ("zero-accuracy-and-bad-version", at("0.2.0", AFTER), None, OONI_ZERO),
]


@pytest.fixture(scope="module")
def verdicts():
    con = connect()
    make_table(
        con,
        "stg_ooni_measurement_summary",
        SUMMARY_COLUMNS,
        [{**MADE_UP, "measurement_id": name, **record} for name, record, _, _ in MEASUREMENTS],
    )
    make_table(
        con,
        "int_ooni_zero_accuracy_measurements",
        ZERO_ACCURACY_COLUMNS,
        [
            {"measurement_id": name, "ooni_zero_accuracy_rule_id": "SIG-B3"}
            for name in ids(MEASUREMENTS)
            if name.startswith("zero-accuracy")
        ],
    )
    build(con, "marts_dim_ooni_probe_version_accuracy", "marts/dims/dim_ooni_probe_version_accuracy.sql")
    build(con, "result", CANDIDATE)
    return rows_by(con, "result", "measurement_id")


@pytest.mark.parametrize("name, record, verdict, gate", MEASUREMENTS, ids=ids(MEASUREMENTS))
def test_measurement_verdict(verdicts, name, record, verdict, gate):
    row = verdicts[name]
    assert (row["ooni_verdict"], row["probe_accuracy_gate"]) == (verdict, gate)


@pytest.mark.parametrize(
    "name, source",
    [
        ("telegram-fine", "PROBE_SUMMARY_FIELD"),
        ("whatsapp-fine", "PROBE_SUMMARY_FIELD"),
        ("signal-fine", "PROBE_SUMMARY_FIELD"),
        ("psiphon-fine", "PROBE_SUMMARY_FIELD"),
        ("dnscheck-fine", "PARTIAL_BOOTSTRAP_ONLY"),
        ("tor", "NOT_IMPLEMENTED"),
    ],
)
def test_verdict_source(verdicts, name, source):  # columns, ooni_verdict_source
    assert verdicts[name]["ooni_verdict_source"] == source


def test_every_measurement_keeps_its_one_row(verdicts):
    assert sorted(verdicts) == sorted(ids(MEASUREMENTS))


# --- one result per single check -------------------------------------------

OBSERVATION = {"observation_id": "VARCHAR", "target": "VARCHAR", **COMMON}
DNS_COLUMNS = {**OBSERVATION, "hostname": "VARCHAR", "answer": "VARCHAR", "answer_type": "VARCHAR", "dns_failure": "VARCHAR"}
TCP_COLUMNS = {
    **OBSERVATION,
    "ip_address": "VARCHAR",
    "port": "BIGINT",
    "connect_success": "BOOLEAN",
    "tcp_failure": "VARCHAR",
}
TLS_COLUMNS = {
    **OBSERVATION,
    "ip_address": "VARCHAR",
    "port": "BIGINT",
    "server_name": "VARCHAR",
    "handshake_success": "BOOLEAN",
    "tls_failure": "VARCHAR",
    "peer_certificate_sha256s": "VARCHAR[]",
}
HTTP_COLUMNS = {**OBSERVATION, "url": "VARCHAR", "status_code": "BIGINT", "http_failure": "VARCHAR"}


def dns(answer=None, failure=None, kind="A", test="whatsapp", hostname="host.example.org"):
    return {"test_name": test, "hostname": hostname, "answer": answer, "answer_type": kind, "dns_failure": failure}


def tcp(success=None, failure=None):
    return {"test_name": "telegram", "ip_address": "192.0.2.10", "port": 443, "connect_success": success, "tcp_failure": failure}


def tls(success=None, failure=None, test="signal", certificates=()):
    return {
        "test_name": test,
        "ip_address": "192.0.2.10",
        "port": 443,
        "server_name": "host.example.org",
        "handshake_success": success,
        "tls_failure": failure,
        "peer_certificate_sha256s": list(certificates),
    }


def http(status=None, failure=None, url="http://host.example.org/", target=None):
    return {"test_name": "telegram", "url": url, "target": target, "status_code": status, "http_failure": failure}


# Signal's two root certificates, from the comment on presents_known_signal_root_ca (TD-69).
OLD_ROOT = "098fd5403f63fef89fba4cb4b98135ca2e73dc42c0ed03a377e8383f2d1fe9ea"
NEW_ROOT = "ddb0f92bb95c8d6fd202ea6e8cc5ccd182b544f8cd696f47d580659ddc9df65a"
OTHER_CERTIFICATE = "0" * 64

# (name, table, record, expected result_state, expected blocking_detail)
# A single check is a blocking signal when its state is BLOCKED and no zero-accuracy rule applies.
CHECKS = [
    # DNS. columns, result_state: a bogus answer is BLOCKED, NXDOMAIN is DOWN, a DNS timeout is UNKNOWN.
    ("dns-answer", "dns", dns("192.0.2.1"), "OK", "dns.ok"),
    # page, TD-68: an answer "shaped like a private/reserved IP". One for each such range.
    ("dns-bogus-127", "dns", dns("127.0.0.1"), "BLOCKED", "dns.bogon"),
    ("dns-bogus-10", "dns", dns("10.1.2.3"), "BLOCKED", "dns.bogon"),
    ("dns-bogus-192.168", "dns", dns("192.168.1.1"), "BLOCKED", "dns.bogon"),
    ("dns-bogus-172.16", "dns", dns("172.16.0.1"), "BLOCKED", "dns.bogon"),
    ("dns-bogus-172.25", "dns", dns("172.25.0.1"), "BLOCKED", "dns.bogon"),
    ("dns-bogus-172.31", "dns", dns("172.31.255.1"), "BLOCKED", "dns.bogon"),
    ("dns-bogus-0.0.0.0", "dns", dns("0.0.0.0"), "BLOCKED", "dns.bogon"),
    ("dns-bogus-loopback-v6", "dns", dns("::1", kind="AAAA"), "BLOCKED", "dns.bogon"),
    ("dns-bogus-fc", "dns", dns("fc00::1", kind="AAAA"), "BLOCKED", "dns.bogon"),
    ("dns-bogus-fd", "dns", dns("fd12::1", kind="AAAA"), "BLOCKED", "dns.bogon"),
    ("dns-bogus-fe80", "dns", dns("fe80::1", kind="AAAA"), "BLOCKED", "dns.bogon"),
    ("dns-172.15-is-public", "dns", dns("172.15.0.1"), "OK", "dns.ok"),
    ("dns-172.32-is-public", "dns", dns("172.32.0.1"), "OK", "dns.ok"),
    # TD-68: only address records count, so a name that starts with fd isn't bogus.
    ("dns-name-that-starts-with-fd", "dns", dns("fd.example.org", kind="CNAME"), "OK", "dns.ok"),
    # page, TD-68: uptime.signal.org "is designed to resolve to 127.0.0.1". In Signal's test only.
    ("dns-signal-test-address", "dns", dns("127.0.0.1", test="signal", hostname="uptime.signal.org"), "OK", "dns.ok"),
    ("dns-signal-other-hostname", "dns", dns("127.0.0.1", test="signal"), "BLOCKED", "dns.bogon"),
    ("dns-signal-test-address-elsewhere", "dns", dns("127.0.0.1", hostname="uptime.signal.org"), "BLOCKED", "dns.bogon"),
    # columns, dns_bogon_events: "a bogon answer, or the probe's own bogon verdict".
    ("dns-probe-says-bogus", "dns", dns(failure="dns_bogon_error"), "BLOCKED", "dns.bogon_probe_reported"),
    ("dns-no-such-name", "dns", dns(failure="dns_nxdomain_error"), "DOWN", "dns.nxdomain"),
    ("dns-no-such-name-short", "dns", dns(failure="nxdomain"), "DOWN", "dns.nxdomain"),
    ("dns-timeout", "dns", dns(failure="generic_timeout_error"), "UNKNOWN", "dns.generic_timeout_error"),
    # columns, blocking_detail: a failure not otherwise classified gives its own name, so it isn't "ok".
    ("dns-answer-and-a-failure", "dns", dns("192.0.2.1", "generic_timeout_error"), "UNKNOWN", "dns.generic_timeout_error"),
    ("dns-every-field-empty", "dns", dns(), "UNKNOWN", "dns.no_answer"),
    # TCP. columns: a reset is BLOCKED, a timeout is DOWN. dim_tcp_failure_evidence: the rest is UNKNOWN.
    ("tcp-connected", "tcp", tcp(True), "OK", "tcp.ok"),
    ("tcp-reset", "tcp", tcp(False, "connection_reset"), "BLOCKED", "tcp.rst"),
    ("tcp-timeout", "tcp", tcp(False, "generic_timeout_error"), "DOWN", "tcp.timeout"),
    ("tcp-timed-out", "tcp", tcp(False, "timed_out"), "DOWN", "tcp.timeout"),
    ("tcp-refused", "tcp", tcp(False, "connection_refused"), "UNKNOWN", "tcp.connection_refused"),
    ("tcp-new-failure", "tcp", tcp(False, "Something_New"), "UNKNOWN", "tcp.something_new"),
    ("tcp-every-field-empty", "tcp", tcp(), "UNKNOWN", "tcp.unknown"),
    # TLS. columns: as TCP. TD-69: an unknown authority is OK only with Signal's own root, in Signal's test.
    ("tls-connected", "tls", tls(True), "OK", "tls.ok"),
    ("tls-reset", "tls", tls(False, "connection_reset"), "BLOCKED", "tls.rst"),
    ("tls-reset-with-signal-root", "tls", tls(False, "connection_reset", certificates=[NEW_ROOT]), "BLOCKED", "tls.rst"),
    ("tls-timeout", "tls", tls(False, "generic_timeout_error"), "DOWN", "tls.timeout"),
    pytest.param(
        "tls-timed-out",
        "tls",
        tls(False, "timed_out"),
        "DOWN",
        "tls.timeout",
        marks=pytest.mark.xfail(
            strict=True,
            reason="The column description says a TLS timeout is DOWN. The SQL looks for 'timeout', which "
            "'timed_out' doesn't contain, so it gives UNKNOWN. TD-80 fixed the same for TCP. No such row "
            "exists in the data (2027-01-02). See TD-194.",
        ),
    ),
    (
        "tls-signal-new-root",
        "tls",
        tls(False, "ssl_unknown_authority", certificates=[OTHER_CERTIFICATE, NEW_ROOT]),
        "OK",
        "tls.ok",
    ),
    ("tls-signal-old-root", "tls", tls(False, "ssl_unknown_authority", certificates=[OLD_ROOT]), "OK", "tls.ok"),
    (
        "tls-signal-other-root",
        "tls",
        tls(False, "ssl_unknown_authority", certificates=[OTHER_CERTIFICATE]),
        "UNKNOWN",
        "tls.ssl_unknown_authority",
    ),
    (
        "tls-signal-root-in-another-test",
        "tls",
        tls(False, "ssl_unknown_authority", test="whatsapp", certificates=[NEW_ROOT]),
        "UNKNOWN",
        "tls.ssl_unknown_authority",
    ),
    (
        "tls-signal-root-and-another-failure",
        "tls",
        tls(False, "ssl_invalid_hostname", certificates=[NEW_ROOT]),
        "UNKNOWN",
        "tls.ssl_invalid_hostname",
    ),
    ("tls-every-field-empty", "tls", tls(), "UNKNOWN", "tls.unknown"),
    # HTTP. columns and page: 451 and a reset on plain http:// are BLOCKED, a reset on https:// is UNKNOWN,
    # a response without a transport failure is OK whatever its status, an HTTP timeout is UNKNOWN.
    ("http-451", "http", http(451), "BLOCKED", "http.451"),
    ("http-200", "http", http(200), "OK", "http.ok"),
    ("http-399", "http", http(399), "OK", "http.ok"),
    ("http-199", "http", http(199), "OK", "http.status_199"),
    ("http-400", "http", http(400), "OK", "http.status_400"),
    ("http-503", "http", http(503), "OK", "http.status_503"),
    # comment on the CASE, "Arm order": 2xx and 3xx come before a transport failure, other statuses after it.
    ("http-200-and-a-failure", "http", http(200, "connection_reset"), "OK", "http.ok"),
    ("http-399-and-a-failure", "http", http(399, "eof_error"), "OK", "http.ok"),
    ("http-503-and-a-failure", "http", http(503, "eof_error"), "UNKNOWN", "http.eof_error"),
    ("http-reset", "http", http(failure="connection_reset"), "BLOCKED", "http.connection_reset"),
    (
        "https-reset",
        "http",
        http(failure="connection_reset", url="https://host.example.org/"),
        "UNKNOWN",
        "http.connection_reset",
    ),
    (
        "http-reset-address-only-in-target",
        "http",
        http(failure="connection_reset", url=None, target="http://host.example.org/"),
        "BLOCKED",
        "http.connection_reset",
    ),
    ("http-timeout", "http", http(failure="generic_timeout_error"), "UNKNOWN", "http.generic_timeout_error"),
    ("http-every-field-empty", "http", http(url=None), "UNKNOWN", "http.unknown"),
    # columns: a zero-accuracy rule leaves result_state as it is; the row is never a blocking signal.
    ("zero-accuracy-dns", "dns", dns("127.0.0.1"), "BLOCKED", "dns.bogon"),
    ("zero-accuracy-tcp", "tcp", tcp(False, "connection_reset"), "BLOCKED", "tcp.rst"),
    ("zero-accuracy-tls", "tls", tls(False, "connection_reset"), "BLOCKED", "tls.rst"),
    ("zero-accuracy-http", "http", http(451), "BLOCKED", "http.451"),
]


@pytest.fixture(scope="module")
def results():
    con = connect()
    for protocol, columns in (("dns", DNS_COLUMNS), ("tcp", TCP_COLUMNS), ("tls", TLS_COLUMNS), ("http", HTTP_COLUMNS)):
        make_table(
            con,
            f"stg_ooni_{protocol}_observations",
            columns,
            [
                {**MADE_UP, "test_version": "1", "measurement_id": f"m-{name}", "observation_id": name, **record}
                for name, table, record, _, _ in plain(CHECKS)
                if table == protocol
            ],
        )
    make_table(
        con,
        "int_ooni_zero_accuracy_measurements",
        ZERO_ACCURACY_COLUMNS,
        [
            {"measurement_id": f"m-{name}", "ooni_zero_accuracy_rule_id": "SIG-B3"}
            for name in ids(CHECKS)
            if name.startswith("zero-accuracy")
        ],
    )
    build(con, "marts_dim_tcp_failure_evidence", "marts/dims/dim_tcp_failure_evidence.sql")
    build(con, "marts_dim_tls_failure_evidence", "marts/dims/dim_tls_failure_evidence.sql")
    build(con, "result", RESULTS)
    return rows_by(con, "result", "observation_id")


@pytest.mark.parametrize("name, table, record, state, detail", CHECKS, ids=ids(CHECKS))
def test_single_check(results, name, table, record, state, detail):
    row = results[name]
    set_aside = name.startswith("zero-accuracy")
    assert (row["protocol"], row["result_state"], row["blocking_detail"]) == (table, state, detail)
    assert row["is_blocking_signal"] is (state == "BLOCKED" and not set_aside)
    assert row["ooni_zero_accuracy_rule_id"] == ("SIG-B3" if set_aside else None)


def test_exclusion_reason_is_set_where_it_should_be_only(results):
    expected = {"tls-signal-new-root": "KNOWN_SIGNAL_ROOT_CA", "tls-signal-old-root": "KNOWN_SIGNAL_ROOT_CA"}
    expected.update({n: "OONI_ZERO_ACCURACY:SIG-B3" for n in ids(CHECKS) if n.startswith("zero-accuracy")})
    assert {n: row["exclusion_reason"] for n, row in results.items() if row["exclusion_reason"]} == expected


def test_every_single_check_keeps_its_one_row(results):
    assert sorted(results) == sorted(ids(CHECKS))
