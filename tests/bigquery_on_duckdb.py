"""Run an asset's own BigQuery SQL on small made-up tables, offline.

sqlglot rewrites the SQL for DuckDB. Nothing is copied: a test that uses this
runs the SQL text that Bruin runs, so a changed rule changes the result.

On a laptop without duckdb or sqlglot the tests are skipped. Where CI is set
(GitHub sets it) a missing package is an error, so these tests can't go quiet
there.
"""

import importlib.util
import os
import re
from pathlib import Path

import pytest
import yaml

ASSETS = Path(__file__).resolve().parents[1] / "Bruin" / "assets"

# The made-up run is for a country that doesn't exist.
VARIABLES = {
    "project_id": "p",
    "iso2": "XX",
    "country": "Testland",
    "start_date": "2024-01-01",
    "end_date": "2024-03-31",
}

HEADER = re.compile(r"/\*\s*@bruin(.*?)@bruin\s*\*/", re.S)


def need_duckdb_and_sqlglot():
    """Call at the top of a test module, before importing anything else from here."""
    missing = [n for n in ("duckdb", "sqlglot") if importlib.util.find_spec(n) is None]
    if not missing:
        return
    message = f"{' and '.join(missing)} not installed, so the SQL can't be run"
    if os.environ.get("CI"):
        raise RuntimeError(message)
    pytest.skip(message, allow_module_level=True)


def header(path):
    return yaml.safe_load(HEADER.search((ASSETS / path).read_text(encoding="utf-8")).group(1))


def body(path):
    return HEADER.sub("", (ASSETS / path).read_text(encoding="utf-8"))


def to_duckdb(sql):
    """BigQuery SQL with Bruin variables -> DuckDB SQL. `p.int.x` becomes int_x."""
    import sqlglot
    from sqlglot import exp

    sql = re.sub(r"\{\{\s*var\.(\w+)\s*\}\}", lambda m: VARIABLES[m.group(1)], sql)
    tree = sqlglot.parse_one(sql, read="bigquery")
    for table in list(tree.find_all(exp.Table)):
        if table.db:
            name = re.sub(r"^p_", "", f"{table.db}_{table.name}".replace(".", "_"))
            table.replace(exp.to_table(name, alias=table.alias or None))
    # COUNTIF over no rows is 0 in BigQuery and NULL in DuckDB. COUNT is 0 in both.
    for countif in list(tree.find_all(exp.CountIf)):
        countif.replace(exp.Count(this=exp.Case().when(countif.this, exp.Literal.number(1))))
    return tree.sql(dialect="duckdb", unsupported_level=sqlglot.ErrorLevel.RAISE)


def connect():
    import duckdb

    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")  # BigQuery reads a time without a zone as UTC
    return con


def make_table(con, name, columns, rows):
    """columns: {name: DuckDB type}. A column that a row leaves out is empty."""
    con.execute(f"CREATE OR REPLACE TABLE {name} ({', '.join(f'{c} {t}' for c, t in columns.items())})")
    for row in rows:
        unknown = set(row) - set(columns)
        assert not unknown, f"{name} has no column {unknown}"
        con.execute(
            f"INSERT INTO {name} ({', '.join(row)}) VALUES ({', '.join('?' for _ in row)})",
            list(row.values()),
        )


def build(con, name, path):
    """Create table `name` from the asset's own SQL."""
    con.execute(f"CREATE OR REPLACE TABLE {name} AS {to_duckdb(body(path))}")


def rows_by(con, name, key):
    result = con.execute(f"SELECT * FROM {name}")
    names = [d[0] for d in result.description]
    rows = [dict(zip(names, r)) for r in result.fetchall()]
    out = {r[key]: r for r in rows}
    assert len(out) == len(rows), f"{name}: a {key} appears more than once"
    return out
