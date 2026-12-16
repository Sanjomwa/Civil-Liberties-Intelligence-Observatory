"""
Static test for TD-186 / P1B-007 (2026-12-16): in int.ooni_experiment_results'
`http` CTE, an HTTP response with a status code and no transport failure is
OK, whatever the status, except 451, which stays BLOCKED. This follows
OONI's own scorers, which count a request with no `failure` as a success
regardless of status. Before this change such rows (Telegram's DC endpoints
answering 404, web.whatsapp.com 400, Signal 403/404/503) were UNKNOWN at
0.40, which kept HTTP's regime confidence pinned to LOW through
unknown_rate -> high_unknown_flag.

This pins the arm order of the three CASE expressions (no BigQuery needed):
  result_state:     451 -> BLOCKED; 2xx/3xx -> OK; failure -> UNKNOWN;
                    any other status -> OK; else UNKNOWN
  blocking_detail:  status-specific code kept (http.status_<n>), so the
                    status stays traceable
  confidence_score: 451 -> 0.90; 2xx/3xx -> 0.70; failure -> 0.40;
                    any other status -> 0.70; else 0.40
"""
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
EXPERIMENT_RESULTS_SQL = (
    REPO_ROOT / "Bruin" / "assets" / "intermediate" / "int.ooni_experiment_results.sql"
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
