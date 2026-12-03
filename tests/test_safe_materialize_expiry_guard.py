"""Unit tests for safe_materialize.py's post-run expiry guard.

Bruin v0.11.664 loads bq.seed and BigQuery python assets through a staging
table with a 24h expiration that the final table inherits. The guard clears
it after every run. These tests use a fake cascade plan and a mocked
BigQuery client; nothing touches BigQuery or bruin.
"""

import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

SAFE_RUN_DIR = Path(__file__).resolve().parents[1] / "Bruin" / "scripts" / "safe_run"
sys.path.insert(0, str(SAFE_RUN_DIR))

import safe_materialize as sm  # noqa: E402

BQ = {"bigquery-default"}
EXPIRY = datetime(2026, 12, 1, 16, 27, 42, tzinfo=timezone.utc)

ASSETS = [
    {"name": "features.seed_with_expiry", "type": "bq.seed", "connection": ""},
    {"name": "features.seed_without_expiry", "type": "bq.seed", "connection": ""},
    {"name": "features.bq_python", "type": "python", "connection": "bigquery-default"},
    {"name": "intelligence.duckdb_python", "type": "python", "connection": "duckdb-parquet"},
    {"name": "features.sql_table", "type": "bq.sql", "connection": ""},
    {"name": "features.seed_out_of_scope", "type": "bq.seed", "connection": ""},
]
SCOPE = {a["name"] for a in ASSETS} - {"features.seed_out_of_scope"}


def make_client(expiries: dict[str, datetime | None], get_error=None, update_error=None):
    client = MagicMock()
    client.project = "proj"

    def get_table(table_id):
        if get_error is not None:
            raise get_error
        return SimpleNamespace(table_id=table_id, expires=expiries[table_id.split(".", 1)[1]])

    client.get_table.side_effect = get_table
    if update_error is not None:
        client.update_table.side_effect = update_error
    return client


def test_targets_include_seeds_and_bq_python_and_skip_duckdb_and_sql():
    targets, skipped = sm.expiry_guard_targets(ASSETS, SCOPE, BQ)
    assert targets == [
        "features.bq_python",
        "features.seed_with_expiry",
        "features.seed_without_expiry",
    ]
    assert skipped == ["intelligence.duckdb_python"]


def test_seed_with_expiry_is_cleared_and_seed_without_is_left_alone():
    client = make_client({
        "features.seed_with_expiry": EXPIRY,
        "features.seed_without_expiry": None,
        "features.bq_python": EXPIRY,
    })
    assert sm.run_expiry_guard(ASSETS, SCOPE, dry_run=False, client=client,
                               bq_connections=BQ) is True
    updated = sorted(call.args[0].table_id for call in client.update_table.call_args_list)
    assert updated == ["proj.features.bq_python", "proj.features.seed_with_expiry"]
    for call in client.update_table.call_args_list:
        table, fields = call.args
        assert table.expires is None
        assert fields == ["expires"]


def test_duckdb_python_asset_is_never_looked_up():
    client = make_client({
        "features.seed_with_expiry": None,
        "features.seed_without_expiry": None,
        "features.bq_python": None,
    })
    sm.run_expiry_guard(ASSETS, SCOPE, dry_run=False, client=client, bq_connections=BQ)
    looked_up = [call.args[0] for call in client.get_table.call_args_list]
    assert "proj.intelligence.duckdb_python" not in looked_up
    assert "proj.features.sql_table" not in looked_up
    client.update_table.assert_not_called()


def test_dry_run_changes_nothing(caplog):
    client = make_client({
        "features.seed_with_expiry": EXPIRY,
        "features.seed_without_expiry": None,
        "features.bq_python": EXPIRY,
    })
    with caplog.at_level(logging.INFO, logger="safe_materialize"):
        assert sm.run_expiry_guard(ASSETS, SCOPE, dry_run=True, client=client,
                                   bq_connections=BQ) is True
    client.update_table.assert_not_called()
    assert "would clear expiration" in caplog.text


def test_update_error_warns_and_fails(caplog):
    client = make_client({
        "features.seed_with_expiry": EXPIRY,
        "features.seed_without_expiry": None,
        "features.bq_python": None,
    }, update_error=RuntimeError("permission denied"))
    with caplog.at_level(logging.INFO, logger="safe_materialize"):
        assert sm.run_expiry_guard(ASSETS, SCOPE, dry_run=False, client=client,
                                   bq_connections=BQ) is False
    assert "WARNING" in caplog.text
    assert "permission denied" in caplog.text


def test_lookup_error_warns_and_fails(caplog):
    client = make_client({}, get_error=RuntimeError("table not found"))
    with caplog.at_level(logging.INFO, logger="safe_materialize"):
        assert sm.run_expiry_guard(ASSETS, SCOPE, dry_run=False, client=client,
                                   bq_connections=BQ) is False
    assert "WARNING" in caplog.text


def test_guard_failure_sets_non_zero_exit(monkeypatch, tmp_path):
    """End to end through main(): bruin and the staleness check succeed,
    the guard fails, the exit code is EXIT_EXPIRY_GUARD_FAILED."""
    asset_file = tmp_path / "seed.asset.yml"
    asset_file.write_text("name: features.seed_with_expiry\ntype: bq.seed\n")
    monkeypatch.setattr(sys, "argv", ["safe_materialize.py", str(asset_file)])
    monkeypatch.setattr(sm, "parse_pipeline", lambda _: ASSETS)
    monkeypatch.setattr(sm, "run_bruin", lambda *_: 0)
    monkeypatch.setattr(sm, "run_staleness_check", lambda: 0)
    monkeypatch.setattr(sm, "bigquery_connection_names", lambda: BQ)
    failing = make_client({}, get_error=RuntimeError("boom"))
    real_guard = sm.run_expiry_guard
    monkeypatch.setattr(sm, "run_expiry_guard",
                        lambda a, s, dry_run: real_guard(a, s, dry_run, client=failing))
    assert sm.main() == sm.EXIT_EXPIRY_GUARD_FAILED


def test_bigquery_connection_names_reads_names_only(tmp_path):
    pytest.importorskip("yaml")  # pinned in the Tests and Live workflows; imported lazily
    cfg = tmp_path / ".bruin.yml"
    cfg.write_text(
        "environments:\n"
        "  default:\n"
        "    connections:\n"
        "      google_cloud_platform:\n"
        "        - name: bigquery-default\n"
        "          project_id: p\n"
        "      duckdb:\n"
        "        - name: duckdb-parquet\n"
    )
    assert sm.bigquery_connection_names(cfg) == {"bigquery-default"}
