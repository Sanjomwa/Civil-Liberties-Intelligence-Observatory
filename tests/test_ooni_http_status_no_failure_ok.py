"""
Static test for TD-186 / P1B-007 (2026-12-16): in int.ooni_experiment_results'
`http` CTE, an HTTP response with a status code and no transport failure is
OK, whatever the status, except 451, which stays BLOCKED. This follows
OONI's own scorers, which count a request with no `failure` as a success
regardless of status. Before this change such rows (Telegram's DC endpoints
answering 404, web.whatsapp.com 400, Signal 403/404/503) were UNKNOWN at
0.40, which kept HTTP's regime confidence pinned to LOW through
unknown_rate -> high_unknown_flag.

TD-186 / P1B-008 (2026-12-16): a connection reset on a plain http://
request is BLOCKED at 0.80, the TCP reset arm's confidence. A plain-HTTP
request has no TLS layer, so this is the only place its reset is recorded.
An https:// reset stays UNKNOWN, because the TLS layer already counts it.

This pins the arm order of the three CASE expressions (no BigQuery needed):
  result_state:     451 -> BLOCKED; 2xx/3xx -> OK; plain-http reset ->
                    BLOCKED; failure -> UNKNOWN; any other status -> OK;
                    else UNKNOWN
  blocking_detail:  status-specific code kept (http.status_<n>), so the
                    status stays traceable; the reset keeps
                    http.connection_reset
  confidence_score: 451 -> 0.90; 2xx/3xx -> 0.70; plain-http reset ->
                    0.80; failure -> 0.40; any other status -> 0.70;
                    else 0.40
"""
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
EXPERIMENT_RESULTS_SQL = (
    REPO_ROOT / "Bruin" / "assets" / "intermediate" / "int.ooni_experiment_results.sql"
)

# P1B-008: the plain-HTTP reset condition, exactly. It must test the
# http:// scheme, so an https:// reset (already counted at the TLS layer)
# never matches it.
HTTP_PLAIN_RESET = (
    "http_failure = 'connection_reset' "
    "AND STARTS_WITH(LOWER(COALESCE(url, target)), 'http://')"
)


def _http_cte_code():
    """The `http AS (...)` CTE's SQL, with `--` comments removed and
    whitespace collapsed."""
    text = EXPERIMENT_RESULTS_SQL.read_text()
    start = text.index("\nhttp AS (")
    end = text.index("\nunioned AS (", start)
    lines = (
        line.split("--", 1)[0] for line in text[start:end].splitlines()
    )
    return re.sub(r"\s+", " ", " ".join(lines)).strip()


def _case_ending(code, alias):
    """Return the WHEN/ELSE arms of the CASE expression aliased `alias`,
    as a list of (condition, value) tuples, in order."""
    # The body may not contain another "CASE ", so the match starts at
    # the CASE nearest to "END AS <alias>", not the CTE's first CASE.
    m = re.search(r"CASE ((?:(?!CASE ).)*?) END AS " + alias + r"\b", code)
    assert m, f"could not find the CASE ... END AS {alias} in the http CTE"
    body = m.group(1)
    arms = re.findall(r"WHEN (.*?) THEN (.*?)(?= WHEN | ELSE |$)", body)
    else_m = re.search(r" ELSE (.*)$", body)
    assert else_m, f"{alias} CASE has no ELSE arm"
    return [(c.strip(), v.strip()) for c, v in arms] + [("ELSE", else_m.group(1).strip())]


def test_result_state_arm_order():
    arms = _case_ending(_http_cte_code(), "result_state")
    assert arms == [
        ("status_code = 451", "'BLOCKED'"),
        ("status_code BETWEEN 200 AND 399", "'OK'"),
        (HTTP_PLAIN_RESET, "'BLOCKED'"),
        ("http_failure IS NOT NULL", "'UNKNOWN'"),
        ("status_code IS NOT NULL", "'OK'"),
        ("ELSE", "'UNKNOWN'"),
    ], (
        "TD-186 regression: the http result_state CASE must put 451 first "
        "(BLOCKED), keep a transport failure UNKNOWN, and score any other "
        f"status with no failure as OK. Found: {arms}"
    )


def test_confidence_score_matches_result_state():
    arms = _case_ending(_http_cte_code(), "confidence_score")
    assert arms == [
        ("status_code = 451", "0.90"),
        ("status_code BETWEEN 200 AND 399", "0.70"),
        (HTTP_PLAIN_RESET, "0.80"),
        ("http_failure IS NOT NULL", "0.40"),
        ("status_code IS NOT NULL", "0.70"),
        ("ELSE", "0.40"),
    ], (
        "TD-186 regression: an HTTP status with no transport failure must "
        "carry the same confidence (0.70) as other OK HTTP rows, and a "
        f"transport failure must stay at 0.40. Found: {arms}"
    )


def test_blocking_detail_keeps_status_code():
    arms = _case_ending(_http_cte_code(), "blocking_detail")
    assert ("status_code IS NOT NULL",
            "CONCAT('http.status_', CAST(status_code AS STRING))") in arms, (
        "TD-186: the status-specific blocking_detail (http.status_<n>) must "
        "be kept so the now-OK rows stay traceable to their status code. "
        f"Found: {arms}"
    )
    assert arms[0] == ("status_code = 451", "'http.451'")


def _tcp_reset_confidence():
    """The TCP CTE's reset-arm confidence literal."""
    text = EXPERIMENT_RESULTS_SQL.read_text()
    m = re.search(
        r"WHEN LOWER\(COALESCE\(tcp_failure, ''\)\) LIKE '%reset%' THEN (0\.\d+)\s*\n"
        r"\s*WHEN connect_success IS TRUE THEN 0\.70",
        text,
    )
    assert m, "could not find the TCP reset arm of the confidence_score CASE"
    return m.group(1)


def test_plain_http_reset_arm_position_and_scope():
    """P1B-008: the plain-HTTP reset arm sits right before the generic
    transport-failure arm in all three CASEs, and only matches http://."""
    code = _http_cte_code()
    for alias, value in [
        ("result_state", "'BLOCKED'"),
        ("blocking_detail", "'http.connection_reset'"),
        ("confidence_score", _tcp_reset_confidence()),
    ]:
        arms = _case_ending(code, alias)
        conds = [c for c, _ in arms]
        assert HTTP_PLAIN_RESET in conds, (
            f"P1B-008: {alias} CASE has no plain-HTTP reset arm. Found: {arms}"
        )
        i = conds.index(HTTP_PLAIN_RESET)
        assert conds[i + 1] == "http_failure IS NOT NULL", (
            f"P1B-008: in {alias}, the plain-HTTP reset arm must come "
            f"immediately before the generic failure arm. Found: {arms}"
        )
        assert conds[:i] == ["status_code = 451", "status_code BETWEEN 200 AND 399"], (
            f"P1B-008: in {alias}, only the 451 and 2xx/3xx arms may come "
            f"before the plain-HTTP reset arm. Found: {arms}"
        )
        assert arms[i][1] == value, (
            f"P1B-008: {alias} for a plain-HTTP reset must be {value} "
            f"(confidence equal to the TCP reset arm's). Found: {arms[i]}"
        )
    assert "'https://'" not in code and "LIKE '%reset%'" not in code, (
        "P1B-008: the http CTE must not match https:// resets or other "
        "reset strings; an https:// reset is counted at the TLS layer."
    )
