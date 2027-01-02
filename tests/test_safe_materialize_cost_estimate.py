"""Unit tests for safe_materialize.py's dry-run cost estimate (TD-169).

subprocess.run is mocked throughout: nothing here touches bruin, bq or the
network. `bruin render` and `bq query --dry_run` are both stood in for.
"""

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

SAFE_RUN_DIR = Path(__file__).resolve().parents[1] / "Bruin" / "scripts" / "safe_run"
sys.path.insert(0, str(SAFE_RUN_DIR))

import safe_materialize as sm  # noqa: E402

GIB = 1024 ** 3
MIB = 1024 ** 2


def sql_asset(name="marts.m", mat="table", path="/x/m.sql"):
    return {
        "name": name,
        "type": "bq.sql",
        "materialization": {"type": mat} if mat else {"type": ""},
        "executable_file": {"path": path},
    }


def bq_json(processed, accuracy="PRECISE", tables=1):
    stats = {
        "totalBytesProcessed": str(processed),
        "totalBytesProcessedAccuracy": accuracy,
        "referencedTables": [{"tableId": f"t{i}"} for i in range(tables)],
    }
    return json.dumps({"statistics": {"query": stats}})


def fake_run(render_rc=0, render_out="CREATE TABLE x AS SELECT 1", bq_rc=0, bq_out=None):
    def run(cmd, **kwargs):
        if cmd[0] == "bruin":
            return SimpleNamespace(returncode=render_rc, stdout=render_out, stderr="render boom")
        assert cmd[0] == "bq"
        assert kwargs.get("input") == render_out  # the rendered SQL goes via stdin
        return SimpleNamespace(returncode=bq_rc, stdout=bq_out or "", stderr="bq boom")
    return run


def estimate(asset, **kw):
    with patch.object(sm.subprocess, "run", side_effect=fake_run(**kw)):
        return sm.estimate_asset(asset)


def test_dry_run_json_is_parsed():
    est = estimate(sql_asset(), bq_out=bq_json(int(1.7 * GIB), tables=3))
    assert est.method == "dry run"
    assert est.billed_bytes == int(1.7 * GIB)
    assert not est.upper_bound


def test_upper_bound_is_flagged():
    est = estimate(sql_asset(), bq_out=bq_json(5 * GIB, accuracy="UPPER_BOUND"))
    assert est.method == "dry run" and est.upper_bound


def test_ten_mib_floor_per_referenced_table():
    # 9.0 MB processed over 3 tables bills 30 MiB, not 9 MB.
    est = estimate(sql_asset(), bq_out=bq_json(9_000_000, tables=3))
    assert est.billed_bytes == 30 * MIB


def test_floor_does_not_lower_a_larger_figure():
    est = estimate(sql_asset(), bq_out=bq_json(100 * MIB, tables=2))
    assert est.billed_bytes == 100 * MIB


def test_lower_bound_uses_measured_fallback():
    est = estimate(sql_asset("stg.ooni_measurements"),
                   bq_out=bq_json(0, accuracy="LOWER_BOUND"))
    assert est.method == "fallback"
    assert est.billed_bytes == sm.MEASURED_REBUILD_GIB["stg.ooni_measurements"] * GIB
    assert "LOWER_BOUND" in est.note


def files(*sizes_and_states):
    return [{"bytes": size, "released": released} for size, released in sizes_and_states]


def test_todays_figure_for_the_base_table_is_the_measured_one():
    est = estimate(sql_asset("stg.ooni_measurements"), bq_out=bq_json(0, accuracy="LOWER_BOUND"))
    assert est.billed_bytes == 61.5 * GIB
    assert est.note.startswith("measured figure;")


def test_the_measured_figure_grows_with_the_released_files(monkeypatch):
    one = sm.growth([{"bytes": 1}]) ** -1  # the size it was measured with
    monkeypatch.setattr(sm, "read_file_list",
                        lambda: files((one, True), (one / 2, True), (one * 9, False)))
    est = estimate(sql_asset("stg.ooni_measurements"), bq_out=bq_json(0, accuracy="LOWER_BOUND"))
    assert est.billed_bytes == pytest.approx(61.5 * 1.5 * GIB)
    assert "x 1.50 for the files added since" in est.note


def test_an_unreadable_file_list_gives_a_warning_and_the_old_figure(monkeypatch, caplog):
    def broken():
        raise RuntimeError("no list")
    monkeypatch.setattr(sm, "read_file_list", broken)
    est = estimate(sql_asset("stg.ooni_measurements"), bq_out=bq_json(0, accuracy="LOWER_BOUND"))
    assert est.billed_bytes == 61.5 * GIB
    assert "may be too low" in caplog.text


def test_lower_bound_without_measured_figure_is_not_estimated():
    est = estimate(sql_asset("marts.unknown_external"),
                   bq_out=bq_json(0, accuracy="LOWER_BOUND"))
    assert est.method == "not estimated" and est.billed_bytes is None


def test_render_failure_falls_back_without_raising():
    est = estimate(sql_asset("int.ooni_zero_accuracy_measurements"), render_rc=1)
    assert est.method == "fallback"
    assert est.billed_bytes == sm.MEASURED_REBUILD_GIB["int.ooni_zero_accuracy_measurements"] * GIB
    assert "render" in est.note


def test_dry_run_failure_without_figure_is_not_estimated():
    est = estimate(sql_asset("marts.unknown"), bq_rc=1)
    assert est.method == "not estimated" and "dry run unavailable" in est.note


def test_unparseable_bq_output_falls_back():
    est = estimate(sql_asset("marts.unknown"), bq_out="not json")
    assert est.method == "not estimated"


def test_timeout_or_missing_cli_never_raises():
    with patch.object(sm.subprocess, "run", side_effect=subprocess.TimeoutExpired("bq", 1)):
        assert sm.estimate_asset(sql_asset("marts.unknown")).method == "not estimated"
    with patch.object(sm.subprocess, "run", side_effect=FileNotFoundError("bruin")):
        assert sm.estimate_asset(sql_asset("marts.unknown")).method == "not estimated"


@pytest.mark.parametrize("asset,fragment", [
    ({"name": "a", "type": "python", "materialization": {"type": "table"}}, "python asset"),
    ({"name": "a", "type": "bq.seed", "materialization": {}}, "bq.seed asset"),
    (sql_asset("a", mat=None), "no table materialization"),
])
def test_non_sql_assets_are_not_estimated_and_run_nothing(asset, fragment):
    with patch.object(sm.subprocess, "run", side_effect=AssertionError("must not run")):
        est = sm.estimate_asset(asset)
    assert est.method == "not estimated" and est.billed_bytes is None
    assert fragment in est.note and est.note.startswith("non-SQL")


def test_fmt_bytes():
    assert sm.fmt_bytes(int(1.718 * GIB)) == "1.7 GiB"
    assert sm.fmt_bytes(GIB) == "1.0 GiB"
    assert sm.fmt_bytes(GIB - 1) == "1024.0 MiB"
    assert sm.fmt_bytes(30 * MIB) == "30.0 MiB"
    assert sm.fmt_bytes(0) == "0.0 MiB"


def test_describe_scope_lines_and_total():
    est = {
        "a": sm.Estimate(2 * GIB, "dry run"),
        "b": sm.Estimate(30 * MIB, "dry run", upper_bound=True),
        "c": sm.Estimate(None, "not estimated", "non-SQL: python asset"),
        "d": sm.Estimate(GIB, "fallback", "measured figure; render failed"),
    }
    text = sm.describe_scope({"a", "b", "c", "d"}, est)
    assert "- a  2.0 GiB  [dry run]" in text
    assert "- b  <= 30.0 MiB  [dry run]" in text
    assert "- c  not estimated (non-SQL: python asset)" in text
    assert "- d  1.0 GiB  [fallback: measured figure; render failed]" in text
    assert "3.0 GiB" in text and "across 3 of 4 asset(s)" in text
    usd = (3 * GIB + 30 * MIB) / 1024 ** 4 * sm.USD_PER_TIB
    assert f"~${usd:.2f}" in text


# TD-173: a failed render or dry run names its reason in the fallback note.

def run_with_streams(stage, stdout, stderr, rc=1):
    """Fail `stage` ("bruin" or "bq") with the given streams; the other succeeds."""
    def run(cmd, **kwargs):
        if cmd[0] == stage:
            return SimpleNamespace(returncode=rc, stdout=stdout, stderr=stderr)
        return SimpleNamespace(returncode=0, stdout="SELECT 1", stderr="")
    return run


def failure_note(stage, stdout, stderr):
    with patch.object(sm.subprocess, "run", side_effect=run_with_streams(stage, stdout, stderr)):
        return sm.estimate_asset(sql_asset("marts.unknown")).note


@pytest.mark.parametrize("stage,prefix", [("bq", "bq dry run failed: "),
                                          ("bruin", "bruin render failed: ")])
def test_failure_reason_from_stderr_only(stage, prefix):
    note = failure_note(stage, stdout="", stderr="\n  first real line  \nsecond line\n")
    assert prefix + "first real line second line" in note


@pytest.mark.parametrize("stage,prefix", [("bq", "bq dry run failed: "),
                                          ("bruin", "bruin render failed: ")])
def test_failure_reason_from_stdout_when_stderr_empty(stage, prefix):
    # bq --dry_run --format=json writes its error to stdout, nothing to stderr.
    out = "Error in query string: Unrecognized name: no_such_column at [1:8]\n"
    note = failure_note(stage, stdout=out, stderr="")
    assert prefix + "Error in query string: Unrecognized name: no_such_column at [1:8]" in note


@pytest.mark.parametrize("stage,prefix", [("bq", "bq dry run failed: "),
                                          ("bruin", "bruin render failed: ")])
def test_failure_reason_when_both_streams_empty(stage, prefix):
    note = failure_note(stage, stdout="", stderr="  \n")
    assert prefix + "no error output (exit 1)" in note


def test_failure_reason_joins_bq_wrapped_lines():
    # Real bq output (2026-12-03): the reason is on the wrapped 2nd/3rd lines.
    out = ("BigQuery error in query operation: Not found: Table encoded-\n"
           "joy-485413-k5:reporting.missing_table\n"
           "was not found in location us-central1\n")
    note = failure_note("bq", stdout=out, stderr="")
    assert "reporting.missing_table was not found in location us-central1" in note


def test_failure_reason_is_cut_to_200_characters():
    proc = SimpleNamespace(returncode=1, stdout="", stderr="x" * 500)
    assert sm.error_reason(proc) == "x" * 200


def test_estimate_scope_never_raises_when_the_pool_fails():
    with patch.object(sm, "estimate_asset", side_effect=RuntimeError("boom")):
        out = sm.estimate_scope([sql_asset("x")], {"x"})
    assert out["x"].method == "not estimated"
