"""Unit tests for fingerprint_tables.py and safe_materialize.py's
--fingerprint hook (TD-178).

A fake BigQuery client stands in throughout: nothing here touches the
network or BigQuery.
"""

import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "Bruin" / "scripts"
sys.path.insert(0, str(SCRIPTS / "fingerprint"))
sys.path.insert(0, str(SCRIPTS / "safe_run"))

import fingerprint_tables as ft  # noqa: E402
import safe_materialize as sm  # noqa: E402

COLUMNS = {
    ("ds", "t"): [
        ("id", "INT64"),
        ("name", "STRING"),
        ("score", "FLOAT64"),
        ("built_at", "TIMESTAMP"),
        ("int_extracted_at", "STRING"),
        ("created", "TIMESTAMP"),
        ("ratio", "FLOAT64"),
    ],
    ("ds", "nofloat"): [("id", "INT64"), ("day", "DATE")],
}


class FakeClient:
    """Answers INFORMATION_SCHEMA, fingerprint and dry-run queries."""

    def __init__(self, values=None, dry_bytes=1000, fail_on=None):
        self.project = "proj"
        self.values = values or {}
        self.dry_bytes = dry_bytes
        self.fail_on = fail_on
        self.queries = []

    def query(self, sql, job_config=None):
        self.queries.append(sql)
        if job_config is not None and getattr(job_config, "dry_run", False):
            return SimpleNamespace(total_bytes_processed=self.dry_bytes)
        m = re.search(r"`proj\.(\w+)`\.INFORMATION_SCHEMA\.COLUMNS", sql)
        if m:
            dataset = m.group(1)
            names = job_config.query_parameters[0].values
            rows = [{"table_name": t, "column_name": c, "data_type": d}
                    for (ds, t), cols in COLUMNS.items()
                    if ds == dataset and t in names for c, d in cols]
            return SimpleNamespace(result=lambda: rows)
        table = re.search(r"FROM `proj\.(\w+\.\w+)`", sql).group(1)
        if table == self.fail_on:
            raise RuntimeError("boom")
        row = self.values.get(table, {"row_count": 3, "categorical_fingerprint": 11,
                                      "rounded_numeric_fingerprint": 22})
        return SimpleNamespace(result=lambda: [row], total_bytes_billed=10485760)


def snap(**tables):
    """Minimal snapshot: table -> (row_count, cat, num, float_columns)."""
    out = {"tables": {}}
    for t, (rows, cat, num, floats) in tables.items():
        out["tables"][t.replace("_", ".", 1)] = {
            "row_count": rows, "categorical_fingerprint": cat,
            "rounded_numeric_fingerprint": num,
            "categorical_columns": ["id"], "float_columns": floats}
    return out


# --- column selection and exclusions ---------------------------------------

def test_select_columns_default_exclusions():
    cols = ft.select_columns(COLUMNS[("ds", "t")], ft.exclusions(""))
    assert cols["categorical_columns"] == ["id", "name"]
    assert cols["float_columns"] == ["score", "ratio"]
    assert cols["excluded_columns"] == ["built_at", "int_extracted_at", "created"]


def test_select_columns_extra_exclusion():
    cols = ft.select_columns(COLUMNS[("ds", "t")], ft.exclusions("name, ratio"))
    assert cols["categorical_columns"] == ["id"]
    assert cols["float_columns"] == ["score"]


def test_fingerprint_sql_rounds_floats_and_handles_no_floats():
    sql = ft.fingerprint_sql("proj.ds.t", ft.select_columns(COLUMNS[("ds", "t")], ft.exclusions("")))
    assert "STRUCT(`id`, `name`)" in sql
    assert "ROUND(`score`, 9) AS `score`" in sql and "ROUND(`ratio`, 9) AS `ratio`" in sql
    assert "built_at" not in sql and "created" not in sql and "int_extracted_at" not in sql
    sql2 = ft.fingerprint_sql("proj.ds.nofloat", ft.select_columns(COLUMNS[("ds", "nofloat")], set()))
    assert "CAST(NULL AS INT64) AS rounded_numeric_fingerprint" in sql2


def test_snapshot_records_columns_values_and_missing_table():
    client = FakeClient()
    out = ft.snapshot(client, ["ds.t", "ds.missing"], ft.exclusions(""))
    t = out["tables"]["ds.t"]
    assert (t["row_count"], t["categorical_fingerprint"], t["rounded_numeric_fingerprint"]) == (3, 11, 22)
    assert t["categorical_columns"] == ["id", "name"] and t["float_columns"] == ["score", "ratio"]
    assert t["bytes_billed"] == 10485760 and t["table"] == "ds.t" and "snapshot_at" in t
    assert "not found" in out["tables"]["ds.missing"]["error"]
    # one INFORMATION_SCHEMA query for the dataset, one SELECT for the table found
    assert sum("INFORMATION_SCHEMA" in q for q in client.queries) == 1
    assert len(client.queries) == 2


def test_snapshot_query_error_is_recorded_not_raised():
    out = ft.snapshot(FakeClient(fail_on="ds.t"), ["ds.t"], set())
    assert "boom" in out["tables"]["ds.t"]["error"]


# --- compare and exit codes -------------------------------------------------

def test_compare_equal():
    a = snap(ds_t=(3, 11, 22, ["x"]))
    code, lines = ft.compare(a, json.loads(json.dumps(a)))
    assert code == ft.EXIT_EQUAL == 0
    assert "categorical equal" in lines[0] and "rounded_numeric equal" in lines[0]


def test_compare_categorical_difference():
    code, _ = ft.compare(snap(ds_t=(3, 11, 22, ["x"])), snap(ds_t=(3, 12, 22, ["x"])))
    assert code == ft.EXIT_DIFFERENT == 1


def test_compare_row_count_difference():
    code, _ = ft.compare(snap(ds_t=(3, 11, 22, ["x"])), snap(ds_t=(4, 11, 22, ["x"])))
    assert code == 1


def test_compare_rounded_numeric_only_difference_warns_exit_2():
    code, lines = ft.compare(snap(ds_t=(3, 11, 22, ["x"])), snap(ds_t=(3, 11, 23, ["x"])))
    assert code == ft.EXIT_ROUNDED_ONLY == 2
    assert lines[-1].startswith("WARNING") and "TD-166" in lines[-1]


def test_compare_categorical_beats_rounded():
    code, _ = ft.compare(snap(ds_t=(3, 11, 22, ["x"])), snap(ds_t=(3, 12, 23, ["x"])))
    assert code == 1


def test_compare_null_vs_null_and_no_floats():
    code, lines = ft.compare(snap(ds_t=(0, None, None, [])), snap(ds_t=(0, None, None, [])))
    assert code == 0
    assert "n/a (no FLOAT64 columns)" in lines[0]


def test_compare_missing_table_and_column_change():
    a = snap(ds_t=(3, 11, 22, ["x"]), ds_u=(1, 1, 1, ["x"]))
    code, lines = ft.compare(a, snap(ds_t=(3, 11, 22, ["x"])))
    assert code == 1 and any("present only in A" in ln for ln in lines)
    code, lines = ft.compare(snap(ds_t=(3, 11, 22, ["x"])), snap(ds_t=(3, 11, 22, ["x", "y"])))
    assert code == 1 and "float_columns changed" in lines[0]


def test_main_compare_exit_codes(tmp_path):
    a, b, c = tmp_path / "a.json", tmp_path / "b.json", tmp_path / "c.json"
    a.write_text(json.dumps(snap(ds_t=(3, 11, 22, ["x"]))))
    b.write_text(json.dumps(snap(ds_t=(3, 11, 22, ["x"]))))
    c.write_text(json.dumps(snap(ds_t=(3, 11, 99, ["x"]))))
    assert ft.main(["compare", str(a), str(b)]) == 0
    assert ft.main(["compare", str(a), str(c)]) == 2


def test_main_snapshot_writes_json(tmp_path):
    out = tmp_path / "s.json"
    assert ft.main(["snapshot", "--tables", "ds.t", "--out", str(out)], client=FakeClient()) == 0
    assert json.loads(out.read_text())["tables"]["ds.t"]["row_count"] == 3
    assert ft.main(["snapshot", "--tables", "ds.missing", "--out", str(out)],
                   client=FakeClient()) == ft.EXIT_SNAPSHOT_ERROR


# --- safe_materialize --fingerprint hook -------------------------------------

def test_fingerprint_flag_off_by_default(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["safe_materialize.py", "x.sql"])
    assert sm.parse_args().fingerprint is False
    monkeypatch.setattr(sys, "argv", ["safe_materialize.py", "--fingerprint", "x.sql"])
    assert sm.parse_args().fingerprint is True


def test_fingerprint_targets_tables_and_seeds_only():
    assets = [
        {"name": "a.t", "type": "bq.sql", "materialization": {"type": "table"}},
        {"name": "a.v", "type": "bq.sql", "materialization": {"type": "view"}},
        {"name": "a.s", "type": "bq.seed"},
        {"name": "a.p", "type": "python"},
        {"name": "a.out", "type": "bq.sql", "materialization": {"type": "table"}},
    ]
    assert sm.fingerprint_targets(assets, {"a.t", "a.v", "a.s", "a.p"}) == ["a.s", "a.t"]


def test_fingerprint_snapshot_estimates_then_snapshots(caplog):
    client = FakeClient(dry_bytes=2 * 1024 ** 3)
    with caplog.at_level("INFO"):
        out = sm.fingerprint_snapshot(["ds.t"], "before", client=client)
    assert out["tables"]["ds.t"]["row_count"] == 3
    assert "dry-run estimate 2.0 GiB billed per snapshot" in caplog.text
    assert sm.fingerprint_snapshot(["ds.t"], "x", client=FakeClient(), estimate_only=True) is None


def test_fingerprint_estimate_applies_10_mib_minimum(caplog):
    client = FakeClient(dry_bytes=31349)
    with caplog.at_level("INFO"):
        sm.fingerprint_snapshot(["ds.t", "ds.nofloat"], "x", client=client, estimate_only=True)
    assert "dry-run estimate 20.0 MiB billed per snapshot" in caplog.text
    # estimate_only: 1 INFORMATION_SCHEMA query + 2 dry runs, no real fingerprint SELECT
    assert len(client.queries) == 3


def test_fingerprint_hook_never_raises(caplog):
    broken = SimpleNamespace(project="proj", query=lambda *a, **k: (_ for _ in ()).throw(OSError("x")))
    assert sm.fingerprint_snapshot(["ds.t"], "before", client=broken) is None
    sm.fingerprint_report(None, None)
    sm.fingerprint_report({"tables": {"ds.t": {}}}, {"tables": {"ds.t": {}}})  # malformed
    assert "fingerprint" in caplog.text


@pytest.mark.parametrize("after_num, code", [(22, 0), (23, 2)])
def test_fingerprint_report_prints_compare(caplog, after_num, code):
    with caplog.at_level("INFO"):
        sm.fingerprint_report(snap(ds_t=(3, 11, 22, ["x"])), snap(ds_t=(3, 11, after_num, ["x"])))
    assert f"compare exit {code}" in caplog.text
