"""Unit tests for the staleness check's build-time signal (TD-174).

The BigQuery client is faked at the row level: each fake __TABLES__ row
carries BOTH creation_time and last_modified_time, so the tests fail if the
check reads the wrong column. Nothing here touches bruin, BigQuery or the
network.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

STALENESS_DIR = (Path(__file__).resolve().parents[1] / "Bruin" / "scripts"
                 / "staleness_check")
sys.path.insert(0, str(STALENESS_DIR))

import check_materialization_staleness as sc  # noqa: E402

DAY_MS = 86_400_000
T0 = 1_780_000_000_000  # an arbitrary epoch-millis base


class FakeClient:
    def __init__(self, rows):
        self.rows = rows
        self.sql = None

    def query(self, sql):
        self.sql = sql
        return SimpleNamespace(result=lambda: self.rows)


def row(table, creation, last_modified):
    ds, tbl = table.split(".")
    return SimpleNamespace(ds=ds, table_id=tbl, creation_time=creation,
                           last_modified_time=last_modified)


MONITORED = {
    "int.up": {"name": "int.up", "upstreams": []},
    "marts.down": {"name": "marts.down",
                   "upstreams": [{"type": "asset", "value": "int.up"}]},
}


def run_check(rows, allowlist=None):
    client = FakeClient(rows)
    build_times = sc.fetch_build_times(client, "proj", ["int", "marts"])
    assert "creation_time" in client.sql
    return sc.evaluate_edges(MONITORED, build_times, allowlist or {})


def test_metadata_only_update_upstream_is_not_a_violation():
    # Upstream built first, downstream built after it. Then a metadata push
    # on the upstream bumps only its last_modified_time past the downstream.
    rows = [
        row("int.up", creation=T0, last_modified=T0 + 3 * DAY_MS),
        row("marts.down", creation=T0 + 60_000, last_modified=T0 + 60_000),
    ]
    checked, skipped, new, allowlisted = run_check(rows)
    assert (checked, skipped) == (1, 0)
    assert new == []
    assert allowlisted == set()


def test_real_rebuild_upstream_after_downstream_still_fails():
    # Upstream was recreated (create+replace) after the downstream was built.
    rows = [
        row("int.up", creation=T0 + 2 * DAY_MS, last_modified=T0 + 2 * DAY_MS),
        row("marts.down", creation=T0, last_modified=T0),
    ]
    checked, _, new, _ = run_check(rows)
    assert checked == 1
    assert len(new) == 1
    assert new[0].startswith("marts.down (built ")
    assert "int.up (rebuilt " in new[0]
    assert "2.0 days newer" in new[0]


def test_metadata_only_update_downstream_does_not_mask_a_real_violation():
    # The downstream's last_modified_time is bumped past a real upstream
    # rebuild; under the old signal this hid the violation.
    rows = [
        row("int.up", creation=T0 + DAY_MS, last_modified=T0 + DAY_MS),
        row("marts.down", creation=T0, last_modified=T0 + 5 * DAY_MS),
    ]
    _, _, new, _ = run_check(rows)
    assert len(new) == 1


def test_allowlisted_rebuild_is_reported_but_not_new():
    rows = [
        row("int.up", creation=T0 + DAY_MS, last_modified=T0 + DAY_MS),
        row("marts.down", creation=T0, last_modified=T0),
    ]
    allow = {("marts.down", "int.up"): {"td_ref": "TD-0", "reason": "r"}}
    _, _, new, allowlisted = run_check(rows, allow)
    assert new == []
    assert allowlisted == {("marts.down", "int.up")}
