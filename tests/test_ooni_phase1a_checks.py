"""Audit Phase 1a (2026-12-16): two custom checks that fail the build.

Static only (no BigQuery). Asserts the two @bruin headers declare:

- int.ooni_measurement_verdicts_candidate: `no_unknown_probe_version`,
  0 rows with probe_accuracy_gate = 'UNKNOWN_VERSION' (P1A-007, TD-182).
  An UNKNOWN_VERSION row is still scored, so a new test or test version
  must be added to marts.dim_ooni_probe_version_accuracy first.
- int.ooni_receive_time: `no_undetermined_date_rule_state`, 0 rows with
  date_rule_state = 'UNDETERMINED' (P1A-004, TD-162). Such a row is a band
  measurement with no usable measurement_uid; refresh the uid band seed
  before re-ingesting.
"""
import re
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

REPO_ROOT = Path(__file__).resolve().parent.parent
ASSETS = REPO_ROOT / "Bruin" / "assets"
CANDIDATE_SQL = ASSETS / "intermediate" / "int.ooni_measurement_verdicts_candidate.sql"
RECEIVE_TIME_SQL = ASSETS / "intermediate" / "int.ooni_receive_time.sql"


def _header(path):
    text = path.read_text()
    block = text.split("/* @bruin", 1)[1].split("@bruin */", 1)[0]
    return yaml.safe_load(block)


def _custom_check(path, name):
    checks = {c["name"]: c for c in _header(path).get("custom_checks", [])}
    assert name in checks, f"{path.name}: custom check {name!r} missing"
    return checks[name]


def _query(check):
    return re.sub(r"\s+", " ", check["query"]).strip()


def test_candidate_fails_on_unknown_probe_version():
    check = _custom_check(CANDIDATE_SQL, "no_unknown_probe_version")
    assert check["value"] == 0
    assert _query(check) == (
        "SELECT COUNT(*) FROM `{{ var.project_id }}.int.ooni_measurement_verdicts_candidate` "
        "WHERE probe_accuracy_gate = 'UNKNOWN_VERSION'"
    )
    assert "marts.dim_ooni_probe_version_accuracy" in check["description"]


def test_receive_time_fails_on_undetermined_rows():
    check = _custom_check(RECEIVE_TIME_SQL, "no_undetermined_date_rule_state")
    assert check["value"] == 0
    assert _query(check) == (
        "SELECT COUNT(*) FROM `{{ var.project_id }}.int.ooni_receive_time` "
        "WHERE date_rule_state = 'UNDETERMINED'"
    )
    assert "seed" in check["description"]


def test_checked_values_are_the_columns_accepted_values():
    """The literals the checks test must stay valid values of their columns."""
    candidate_cols = {c["name"]: c for c in _header(CANDIDATE_SQL)["columns"]}
    gate_values = next(
        c["value"] for c in candidate_cols["probe_accuracy_gate"]["checks"]
        if c["name"] == "accepted_values"
    )
    assert "UNKNOWN_VERSION" in gate_values

    rt_cols = {c["name"]: c for c in _header(RECEIVE_TIME_SQL)["columns"]}
    state_values = next(
        c["value"] for c in rt_cols["date_rule_state"]["checks"]
        if c["name"] == "accepted_values"
    )
    assert "UNDETERMINED" in state_values
