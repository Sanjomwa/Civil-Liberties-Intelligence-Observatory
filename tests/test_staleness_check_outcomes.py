"""The staleness check's exit codes (ADR-0005, TD-194): missing tables, seeds,
entries past their date, and a run that checked nothing. Runs the script's own
main() with stand-ins for bruin and BigQuery. Offline.
"""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "Bruin" / "scripts"
sys.path[:0] = [str(SCRIPTS / "staleness_check"), str(SCRIPTS / "safe_run")]

import check_materialization_staleness as sc  # noqa: E402
import safe_materialize as sm  # noqa: E402

DAY = 86_400_000
T0 = 1_780_000_000_000


def table(name, *upstreams):
    return {
        "name": name, "type": "bq.sql", "materialization": {"type": "table"},
        "upstreams": [{"type": "asset", "value": u} for u in upstreams],
    }


PIPELINE = [
    {"name": "features.seed", "type": "bq.seed"},
    table("int.up"),
    table("marts.down", "int.up", "features.seed"),
]
BUILT = {"features.seed": T0, "int.up": T0 + DAY, "marts.down": T0 + 2 * DAY}


@pytest.fixture
def run(monkeypatch, tmp_path):
    def go(built, entries=(), assets=PIPELINE):
        rows = [
            SimpleNamespace(ds=n.split(".")[0], table_id=n.split(".")[1], creation_time=t)
            for n, t in built.items()
        ]
        client = SimpleNamespace(query=lambda sql: SimpleNamespace(result=lambda: rows))
        monkeypatch.setattr(sc, "parse_pipeline", lambda path: assets)
        monkeypatch.setattr(sc.bigquery, "Client", lambda project: client)
        allowlist = tmp_path / "allowlist.json"
        allowlist.write_text(json.dumps(list(entries)))
        monkeypatch.setattr(sys, "argv", ["check", "--project-id", "p", "--allowlist", str(allowlist)])
        return sc.main()

    return go


def without(name):
    return {n: t for n, t in BUILT.items() if n != name}


def entry(until="2999-12-31", **names):
    return {**names, "td_ref": "TD-0", "reason": "made up", "until": until}


EDGE = {"downstream": "marts.down", "upstream": "int.up"}
STALE = {**BUILT, "int.up": T0 + 3 * DAY}


def test_everything_in_order_passes(run):
    assert run(BUILT) == 0


def test_a_stale_table_still_fails(run):
    assert run(STALE) == 1


@pytest.mark.parametrize("name", ["int.up", "features.seed"])
def test_a_missing_table_or_seed_fails_with_3(run, name, caplog):
    assert run(without(name)) == 3
    assert f"MISSING TABLE: {name}" in caplog.text


def test_a_missing_table_on_the_allowlist_passes(run):
    assert run(without("int.up"), [entry(missing_table="int.up")]) == 0


def test_an_edge_entry_does_not_excuse_a_missing_table(run):
    assert run(without("int.up"), [entry(**EDGE)]) == 3


def test_a_missing_table_comes_before_a_stale_one(run):
    assets = [*PIPELINE, table("marts.other")]
    assert run(STALE, assets=assets) == 3


@pytest.mark.parametrize(
    "built, assets",
    [({}, PIPELINE), ({"int.up": T0}, [table("int.up")]), ({}, [])],
    ids=["all tables missing", "no edge in the pipeline", "nothing monitored"],
)
def test_no_edge_checked_is_an_operational_error(run, built, assets):
    assert run(built, assets=assets) == 2


def test_a_reloaded_seed_shows_the_tables_built_before_it(run, caplog):
    assert run({**BUILT, "features.seed": T0 + 5 * DAY}) == 1
    assert "marts.down" in caplog.text and "features.seed (rebuilt" in caplog.text


def test_an_entry_in_force_excuses_its_edge(run):
    assert run(STALE, [entry(**EDGE)]) == 0


def test_an_entry_past_its_date_is_a_violation(run, caplog):
    assert run(STALE, [entry("2026-12-31", **EDGE)]) == 1
    assert "NEW STALENESS" in caplog.text and "PAST ITS DATE" in caplog.text


def test_an_entry_past_its_date_is_a_violation_even_if_nothing_is_stale(run):
    assert run(BUILT, [entry("2026-12-31", **EDGE)]) == 1


def test_a_missing_table_whose_entry_is_past_its_date(run):
    assert run(without("int.up"), [entry("2026-12-31", missing_table="int.up")]) == 3


def test_an_entry_holds_on_its_last_day(tmp_path):
    path = tmp_path / "a.json"
    path.write_text(json.dumps([entry("2027-01-02", **EDGE)]))
    day = sc.date(2027, 1, 2)
    assert len(sc.load_allowlist(path, day)[0]) == 1
    assert len(sc.load_allowlist(path, sc.date(2027, 1, 3))[2]) == 1


@pytest.mark.parametrize(
    "bad",
    [
        {k: v for k, v in entry(**EDGE).items() if k != "until"},
        entry("next spring", **EDGE),
        entry("2027-01-02", missing_table="a.b", downstream="c.d"),
        entry(missing_table=""),
        {**entry(**EDGE), "td_ref": ""},
        "marts.down",
    ],
    ids=["no date", "not a date", "both shapes", "no name", "no reference", "not an object"],
)
def test_a_malformed_entry_is_an_operational_error(run, bad):
    with pytest.raises(SystemExit) as stop:
        run(BUILT, [bad])
    assert stop.value.code == 2


@pytest.mark.parametrize("staleness, wrapper", [(0, 0), (1, 1), (2, 2), (3, 6)])
def test_the_rebuild_wrapper_keeps_a_missing_table_apart_from_refused(monkeypatch, tmp_path, staleness, wrapper):
    asset_file = tmp_path / "a.sql"
    asset_file.write_text("/* @bruin\nname: int.up\ntype: bq.sql\n@bruin */\nSELECT 1\n")
    monkeypatch.setattr(sys, "argv", ["safe_materialize.py", str(asset_file)])
    monkeypatch.setattr(sm, "parse_pipeline", lambda path: [table("int.up")])
    monkeypatch.setattr(sm, "run_bruin", lambda *args: 0)
    monkeypatch.setattr(sm, "run_expiry_guard", lambda *args, **kwargs: True)
    monkeypatch.setattr(sm, "estimate_scope", lambda *args: {})  # a BigQuery dry run otherwise
    monkeypatch.setattr(sm, "describe_scope", lambda *args: "")
    monkeypatch.setattr(sm, "run_staleness_check", lambda: staleness)
    assert sm.EXIT_REFUSED == 3
    assert sm.main() == wrapper
