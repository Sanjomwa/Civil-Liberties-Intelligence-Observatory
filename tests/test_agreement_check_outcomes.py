"""The agreement check's exit codes and summary (ADR-0013, TD-194).

Runs the script's own main() with stand-ins for BigQuery and OONI. Nothing here
reaches the network, and the panel and the other files are made up in tmp_path.
"""

import importlib.util
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("yaml")
requests = pytest.importorskip("requests")
pytest.importorskip("google.cloud.bigquery")

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "Bruin" / "scripts" / "agreement_check" / "ooni_agreement_check.py"
)
REBUILT = datetime(2027, 1, 1, 12, tzinfo=timezone.utc)
EARLIER = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)

OK = {"anomaly": False, "confirmed": False, "failure": False}
ANOMALY = {"anomaly": True, "confirmed": False, "failure": False}
FAILURE = {"anomaly": False, "confirmed": False, "failure": True}


@pytest.fixture(scope="module")
def check():
    spec = importlib.util.spec_from_file_location("agreement_check_outcomes_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sampled(verdict, answer, accuracy=None, returned=True):
    """One sampled measurement: CLIO's verdict and OONI's answer."""
    return {"verdict": verdict, "answer": answer, "accuracy": accuracy, "returned": returned}


def panel_row(verdict="OK", now="OK", answer=OK, recorded=OK, refreshed=REBUILT, returned=True):
    return {
        "verdict": verdict, "now": now, "answer": answer, "recorded": recorded,
        "refreshed": refreshed, "returned": returned,
    }


class BigQueryStandIn:
    """Answers the two sampling queries; records what is written."""

    def __init__(self, rows, error=None, reject=()):
        self.rows, self.error, self.reject = rows, error, reject
        self.written, self.queries = {}, []

    def query(self, sql, job_config=None):
        self.queries.append(sql)
        if self.error:
            raise self.error
        if "COUNT(*) AS n" in sql:
            answer = [{"ooni_verdict": "any", "failure_type": "none", "n": len(self.rows)}] if self.rows else []
        elif "ORDER BY RAND()" in sql:
            answer = self.rows
        else:
            answer = []  # CREATE and ALTER of the audit tables
        return SimpleNamespace(result=lambda: answer)

    def get_table(self, name):
        return SimpleNamespace(modified=REBUILT)

    def get_dataset(self, name):
        return object()

    def insert_rows_json(self, table, rows):
        name = table.split(".")[-1]
        self.written.setdefault(name, []).extend(rows)
        return [{"index": 0, "errors": ["no such field"]}] if name in self.reject else []


@pytest.fixture
def run(check, monkeypatch, tmp_path):
    """run(sample, panel) -> (exit code, summary, the BigQuery stand-in)."""

    def go(sample, panel=(), test_type="telegram", options=(), error=None, reject=(), oonis_errors=(),
           allowlist=()):
        rows, entries, answers = [], [], {}
        for i, s in enumerate(sample):
            report = f"sampled-{i}"
            rows.append({
                "measurement_id": f"id-{report}", "test_name": test_type, "ooni_verdict": s["verdict"],
                "failure_type": "none", "report_id": report, "input": None,
            })
            answers[report] = [
                {"input": None, **s["answer"], "scores": {} if s["accuracy"] is None else {"accuracy": s["accuracy"]}}
            ] if s["returned"] else []
        for i, p in enumerate(panel):
            report = f"panel-{i}"
            entries.append({
                "test_name": test_type, "measurement_id": f"id-{report}", "report_id": report, "input": None,
                "clio_verdict": p["verdict"], "clio_verdict_now": p["now"],
                **{f"ooni_{k}": v for k, v in p["recorded"].items()},
                "clio_verdict_refreshed_at": p["refreshed"].isoformat(),
                "clio_verdict_source": {"verdict_table_modified": p["refreshed"].isoformat()},
            })
            answers[report] = [{"input": None, **p["answer"], "scores": {}}] if p["returned"] else []

        def fetch_report(report_id):
            if report_id in oonis_errors:
                raise requests.ConnectionError("made-up error")
            return answers[report_id]

        for name, content in {
            "PANEL_PATH": {"entries": entries},
            "COVERAGE_LOG_PATH": {"cells": {}},
            "ALLOWLIST_PATH": {"entries": list(allowlist)},
        }.items():
            path = tmp_path / name
            path.write_text(json.dumps(content))  # JSON is YAML too
            monkeypatch.setattr(check, name, path)
        summary = tmp_path / "summary.md"
        summary.unlink(missing_ok=True)
        client = BigQueryStandIn(rows, error, reject)
        monkeypatch.setattr(check, "CHECKPOINT_DIR", tmp_path / "checkpoints")
        monkeypatch.setattr(check, "bq_client", lambda project: client)
        monkeypatch.setattr(check, "fetch_report", fetch_report)
        monkeypatch.setattr(check.time, "sleep", lambda seconds: None)
        monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
        monkeypatch.setattr(
            sys, "argv", ["check", "--project-id", "p", "--mode", "monitor", "--test-type", test_type, *options]
        )
        code = check.main()
        return code, summary.read_text(encoding="utf-8") if summary.exists() else "", client

    return go


GOOD = [sampled("OK", OK), sampled("ANOMALOUS", ANOMALY)] * 5
GOOD_PANEL = [panel_row()] * 5
FAILED_AS_ANOMALY = {
    "test_name": "psiphon", "clio_verdict": "FAILED", "ooni_anomaly": True, "ooni_confirmed": False,
    "ooni_failure": False, "hostname_or_target": None, "td_ref": "TD-0", "reason": "made up",
}


def table_value(summary, label):
    return int(re.search(rf"^\| {re.escape(label)} \| (\d+) \|$", summary, re.M).group(1))


# --- what passed or failed before, unchanged ---------------------------------


def test_a_clean_run_passes(run):
    code, summary, client = run(GOOD, GOOD_PANEL)
    assert code == 0
    assert summary.startswith("### PASS (exit 0)")
    assert table_value(summary, "Agree with OONI") == 10
    assert table_value(summary, "OONI's answer checked") == 5
    assert table_value(summary, "CLIO's verdict checked too") == 5
    assert client.written["ooni_agreement_runs"][0]["exit_code"] == 0
    assert client.written["ooni_agreement_runs"][0]["panel_status"] == "UNCHANGED"
    assert len(client.written["ooni_agreement_findings"]) == 15


def test_a_new_disagreement(run):
    code, summary, _ = run(GOOD + [sampled("OK", ANOMALY)], GOOD_PANEL)
    assert code == 1
    assert summary.startswith("### FAIL (exit 1)")
    assert table_value(summary, "Disagree, new") == 1


def test_clios_verdict_changed_on_the_panel(run):
    code, summary, _ = run(GOOD, GOOD_PANEL + [panel_row(now="ANOMALOUS")])
    assert code == 2
    assert "CLIO's verdict changed on 1 panel row(s)" in summary


def test_a_panel_row_gone_from_clio(run):
    code, summary, _ = run(GOOD, GOOD_PANEL + [panel_row(now="MISSING")])
    assert code == 2
    assert "1 panel row(s) are gone" in summary


def test_oonis_answer_changed_on_the_panel(run):
    code, summary, _ = run(GOOD, GOOD_PANEL + [panel_row(answer=ANOMALY)])
    assert code == 3
    assert summary.startswith("### WARN (exit 3)")


def test_too_many_errors_at_ooni(run):
    code, summary, _ = run(GOOD, oonis_errors={f"sampled-{i}" for i in range(3)})
    assert code == 4
    assert "30% of the requests to OONI failed" in summary


# --- 1. no PASS without a comparison -----------------------------------------


def test_nothing_compared_is_inconclusive(run):
    code, summary, _ = run([sampled(None, FAILURE, 0.0)] * 5, GOOD_PANEL)
    assert code == 4
    assert "No sampled row was compared with OONI" in summary


@pytest.mark.parametrize("lost, expected", [(2, 0), (3, 4)])
def test_sampled_rows_without_a_match(run, lost, expected):
    code, summary, _ = run(GOOD[lost:] + [sampled("OK", OK, returned=False)] * lost, GOOD_PANEL)
    assert code == expected
    assert table_value(summary, "Not returned by OONI") == lost
    assert (f"{lost} of 10 sampled rows came back without a match" in summary) == (expected == 4)


@pytest.mark.parametrize("lost, expected", [(1, 0), (2, 4)])
def test_panel_rows_without_a_match(run, lost, expected):
    code, summary, _ = run(GOOD, GOOD_PANEL[lost:] + [panel_row(returned=False)] * lost)
    assert code == expected
    assert f"| OONI's answer checked | {5 - lost} |" in summary
    assert (f"{lost} of 5 panel rows came back without a match" in summary) == (expected == 4)


# --- 2. no verdict in CLIO ----------------------------------------------------


def test_ooni_scores_a_row_without_a_clio_verdict(run):
    code, summary, _ = run(GOOD + [sampled(None, ANOMALY, 1.0)], GOOD_PANEL)
    assert code == 1
    assert "OONI scores 1 sampled row(s) that have no verdict in CLIO" in summary
    assert table_value(summary, "No verdict in CLIO, but OONI scores it") == 1


def test_no_verdict_and_no_weight_or_none_stated_is_only_counted(run):
    code, summary, _ = run(GOOD + [sampled(None, FAILURE, 0.0), sampled(None, ANOMALY)], GOOD_PANEL)
    assert code == 0
    assert table_value(summary, "No verdict in CLIO, no weight at OONI either") == 1
    assert table_value(summary, "No verdict in CLIO, OONI states no weight") == 1
    assert table_value(summary, "No verdict in CLIO, but OONI scores it") == 0


# --- 3. the true reason -------------------------------------------------------


def test_a_stale_panel_has_its_own_code(run):
    code, summary, client = run(GOOD, [panel_row(refreshed=EARLIER)] * 5)
    assert code == 6
    assert summary.startswith("### STALE PANEL (exit 6)")
    assert table_value(summary, "CLIO's verdict checked too") == 0
    assert client.written["ooni_agreement_runs"][0]["panel_status"] == "STALE"


def test_a_stale_panel_does_not_hide_a_disagreement(run):
    code, summary, _ = run(GOOD + [sampled("OK", ANOMALY)], [panel_row(refreshed=EARLIER)] * 5)
    assert code == 1
    assert "(exit 1)\n" in summary and "(exit 6)\n" in summary


def test_a_stale_row_does_not_hide_a_regression_on_another(run):
    code, _, client = run(GOOD, [panel_row(refreshed=EARLIER), panel_row(now="ANOMALOUS")])
    assert code == 2
    assert client.written["ooni_agreement_runs"][0]["panel_status"] == "REGRESSION"


def test_a_bigquery_failure(run):
    code, summary, _ = run(GOOD, error=RuntimeError("quota"))
    assert code == 5
    assert summary.startswith("### ERROR (exit 5)")
    assert "RuntimeError" in summary


@pytest.mark.parametrize("table", ["ooni_agreement_runs", "ooni_agreement_findings"])
def test_rejected_result_rows(run, table):
    code, summary, client = run(GOOD, GOOD_PANEL, reject=[table])
    assert code == 5
    assert "BigQuery rejected" in summary
    assert table_value(summary, "Agree with OONI") == 10  # what was compared is still told
    if table == "ooni_agreement_findings":
        assert client.written["ooni_agreement_runs"][0]["exit_code"] == 5


def test_the_order_of_severity(check):
    left = [(code, "") for code in (0, 3, 6, 1, 2, 4, 5)]
    order = []
    while left:
        order.append(check.exit_code_for(left))
        left = [c for c in left if c[0] != order[-1]]
    assert order == [5, 4, 2, 1, 6, 3, 0]


# --- 4. the summary -----------------------------------------------------------


def test_only_allow_listed_disagreements_are_called_that(run):
    """Psiphon, 2 January 2027: PASS with 0 that agree and 75 that disagree."""
    code, summary, _ = run(
        [sampled("FAILED", ANOMALY, 1.0)] * 75 + [sampled(None, FAILURE, 0.0)] * 10,
        GOOD_PANEL, test_type="psiphon", allowlist=[FAILED_AS_ANOMALY],
    )
    assert code == 0
    assert "**No sampled row agrees with OONI.** All 75 compared rows disagree" in summary
    assert table_value(summary, "Disagree, on the allow list") == 75


def test_a_test_without_a_panel_says_so(run):
    """dnscheck, 2 January 2027: "panel unchanged", and it has no panel."""
    code, summary, client = run([sampled("FAILED", FAILURE, 0.0)] * 5, test_type="dnscheck")
    assert code == 0
    assert "**This test has no panel,**" in summary
    assert "unchanged" not in summary.lower()
    assert "OONI gives no weight to 5 of the 5 compared rows" in summary
    assert client.written["ooni_agreement_runs"][0]["panel_status"] == "EMPTY"


def test_no_summary_file_outside_github(run, monkeypatch, check):
    run(GOOD, GOOD_PANEL)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY")
    check.write_summary("text")  # only logs


def test_a_summary_that_cannot_be_written(check, run, monkeypatch, tmp_path):
    def cannot(text):
        raise OSError("disk full")

    monkeypatch.setattr(check, "write_summary", cannot)
    code, _, _ = run(GOOD, GOOD_PANEL)
    assert code == 5


def test_the_workflow_speaks_only_if_the_script_did_not():
    yaml = pytest.importorskip("yaml")
    path = SCRIPT.parents[3] / ".github" / "workflows" / "ooni-agreement-check.yml"
    steps = yaml.safe_load(path.read_text())["jobs"]["ooni-agreement-check"]["steps"]
    assert steps[-1]["if"] == "always() && steps.agreement_check.outputs.summary_written != 'true'"
    assert "PASS" not in steps[-1]["run"]


# --- 5. --dry-run -------------------------------------------------------------


def test_dry_run_samples_and_writes_nothing(run, tmp_path):
    code, summary, client = run(GOOD, GOOD_PANEL, options=["--dry-run"])
    assert code == 0
    assert "DRY RUN" in summary and "Nothing was compared" in summary and "PASS" not in summary
    assert client.queries and not client.written
    assert json.loads((tmp_path / "COVERAGE_LOG_PATH").read_text()) == {"cells": {}}


# --- 6. empty sample, unknown name --------------------------------------------


def test_an_empty_sample(run):
    code, summary, _ = run([], GOOD_PANEL)
    assert code == 5
    assert "the sample for telegram is empty" in summary


def test_an_unknown_test(run):
    code, summary, client = run(GOOD, test_type="telegramm")
    assert code == 5
    assert "'telegramm' isn't a known test" in summary
    assert not client.queries


def test_wrong_usage_is_not_a_panel_regression(check, monkeypatch, tmp_path):
    """argparse's own exit code is 2."""
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "s.md"))
    monkeypatch.setattr(sys, "argv", ["check", "--mode", "nonsense"])
    assert check.main() == 5
