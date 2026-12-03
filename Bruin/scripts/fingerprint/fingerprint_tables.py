#!/usr/bin/env python3
"""
fingerprint_tables.py
=====================
Read-only before/after table fingerprints for BigQuery (TD-178).

Rebuild sessions have compared tables before and after a rebuild by hand,
with two order-independent fingerprints. This script records them the same
way every time.

SNAPSHOT
--------
    python Bruin/scripts/fingerprint/fingerprint_tables.py snapshot \\
        --tables marts.dim_dates reporting.asn_behavior_profile_mart \\
        --out before.json [--exclude-columns col,col]

For each table this records three values:
  * row_count: COUNT(*)
  * categorical_fingerprint:
        BIT_XOR(FARM_FINGERPRINT(TO_JSON_STRING(STRUCT(<columns>))))
    over every column that is neither FLOAT64 nor TIMESTAMP
  * rounded_numeric_fingerprint: the same expression over the FLOAT64
    columns, each wrapped in ROUND(x, 9). It is null (reported as n/a)
    when the table has no FLOAT64 column.

Column lists come from the dataset's INFORMATION_SCHEMA.COLUMNS: one query
per dataset, which bills BigQuery's 10 MiB minimum. These columns are always
left out:
  * TIMESTAMP columns (build times differ on every rebuild);
  * int_extracted_at and built_at, by default;
  * anything named in --exclude-columns.

COMPARE
-------
    python Bruin/scripts/fingerprint/fingerprint_tables.py compare A.json B.json

For each table, reports whether each of the three values is equal or
different. Exit codes:
    0  every table equal on all three values
    1  a row-count or categorical difference, a table present in only one
       snapshot, or a change in the column set fingerprinted
    2  the ONLY differences are in rounded_numeric_fingerprint. This is a
       warning, not a proven change: an exact average that sits on a
       ninth-decimal half-way point can round either way between rebuilds
       (TD-166).
Null against null counts as equal. `snapshot` itself exits 3 if any table
could not be fingerprinted (the JSON is still written, with an `error`
entry for that table).

COST
----
Read-only: SELECT statements only, never DDL or DML. Each snapshot sends
one INFORMATION_SCHEMA query per dataset (10 MiB minimum each), plus one
SELECT per table. That SELECT reads every fingerprinted column in full, so
it bills roughly the table's size minus its TIMESTAMP and excluded columns,
and at least 10 MiB. dry_run_bytes() gives that figure before anything
runs. A wide raw table such as stg.ooni_measurements bills tens of GiB per
snapshot.

KNOWN LIMITATIONS
-----------------
  * BIT_XOR cancels pairs of identical rows. Tables {a,a,b,b} and
    {c,c,d,d} have the same count and the same fingerprint (0). A table
    with duplicate rows can therefore change without the categorical
    fingerprint changing; row_count catches only some of those cases.
  * FLOAT64 values nested inside STRUCT or ARRAY columns are part of the
    categorical fingerprint, not rounded. Only top-level FLOAT64 columns go
    to the rounded-numeric fingerprint.
  * The rounded-numeric fingerprint covers the FLOAT64 columns alone, so it
    does not record which row a value belongs to. The categorical
    fingerprint covers the row keys.
"""

import argparse
import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timezone

DEFAULT_EXCLUDED_COLUMNS = ("int_extracted_at", "built_at")
FLOAT_TYPES = {"FLOAT64"}
SKIPPED_TYPES = {"TIMESTAMP"}
ROUND_DIGITS = 9

EXIT_EQUAL = 0
EXIT_DIFFERENT = 1
EXIT_ROUNDED_ONLY = 2
EXIT_SNAPSHOT_ERROR = 3

VALUE_KEYS = ("row_count", "categorical_fingerprint", "rounded_numeric_fingerprint")


def make_client(project: str | None = None):
    from google.cloud import bigquery

    return bigquery.Client(project=project or os.environ.get("GOOGLE_CLOUD_PROJECT")
                           or os.environ.get("GCP_PROJECT_ID"))


def split_table(name: str, default_project: str) -> tuple[str, str, str]:
    """`ds.t` or `project.ds.t` -> (project, dataset, table)."""
    parts = name.split(".")
    if len(parts) == 2:
        return default_project, parts[0], parts[1]
    if len(parts) == 3:
        return parts[0], parts[1], parts[2]
    raise ValueError(f"table must be ds.table or project.ds.table, got {name!r}")


def select_columns(columns: list[tuple[str, str]], exclude: set[str]) -> dict:
    """Split (column_name, data_type) pairs, in table order, into the
    categorical and float column lists, and the columns left out."""
    categorical, floats, excluded = [], [], []
    for name, data_type in columns:
        if name in exclude or data_type in SKIPPED_TYPES:
            excluded.append(name)
        elif data_type in FLOAT_TYPES:
            floats.append(name)
        else:
            categorical.append(name)
    return {"categorical_columns": categorical, "float_columns": floats,
            "excluded_columns": excluded}


def fetch_columns(client, tables: list[str]) -> dict[str, list[tuple[str, str]]]:
    """Columns of each table, in ordinal order, from INFORMATION_SCHEMA.COLUMNS.
    One query per (project, dataset). A table with no rows there is absent."""
    from google.cloud import bigquery

    by_dataset: dict[tuple[str, str], list[str]] = defaultdict(list)
    for t in tables:
        project, dataset, table = split_table(t, client.project)
        by_dataset[(project, dataset)].append(table)
    out: dict[str, list[tuple[str, str]]] = {}
    for (project, dataset), names in by_dataset.items():
        sql = (
            f"SELECT table_name, column_name, data_type\n"
            f"FROM `{project}.{dataset}`.INFORMATION_SCHEMA.COLUMNS\n"
            f"WHERE table_name IN UNNEST(@tables)\n"
            f"ORDER BY table_name, ordinal_position"
        )
        cfg = bigquery.QueryJobConfig(query_parameters=[
            bigquery.ArrayQueryParameter("tables", "STRING", names)])
        for row in client.query(sql, job_config=cfg).result():
            key = next(t for t in tables
                       if split_table(t, client.project) == (project, dataset, row["table_name"]))
            out.setdefault(key, []).append((row["column_name"], row["data_type"]))
    return out


def _quote(col: str) -> str:
    return f"`{col}`"


def fingerprint_sql(full_table: str, cols: dict) -> str:
    """The one SELECT per table. Column order is fixed by INFORMATION_SCHEMA."""
    if cols["categorical_columns"]:
        fields = ", ".join(_quote(c) for c in cols["categorical_columns"])
        cat = f"BIT_XOR(FARM_FINGERPRINT(TO_JSON_STRING(STRUCT({fields}))))"
    else:
        cat = "CAST(NULL AS INT64)"
    if cols["float_columns"]:
        fields = ", ".join(f"ROUND({_quote(c)}, {ROUND_DIGITS}) AS {_quote(c)}"
                           for c in cols["float_columns"])
        num = f"BIT_XOR(FARM_FINGERPRINT(TO_JSON_STRING(STRUCT({fields}))))"
    else:
        num = "CAST(NULL AS INT64)"
    return (f"SELECT COUNT(*) AS row_count,\n"
            f"       {cat} AS categorical_fingerprint,\n"
            f"       {num} AS rounded_numeric_fingerprint\n"
            f"FROM `{full_table}`")


def plan(client, tables: list[str], exclude: set[str]) -> dict[str, dict]:
    """Per table: its columns split for fingerprinting and its SQL, or an
    error if the table has no columns in INFORMATION_SCHEMA (missing)."""
    columns = fetch_columns(client, tables)
    plans = {}
    for t in tables:
        project, dataset, table = split_table(t, client.project)
        if t not in columns:
            plans[t] = {"error": f"{project}.{dataset}.{table} not found in INFORMATION_SCHEMA.COLUMNS"}
            continue
        cols = select_columns(columns[t], exclude)
        plans[t] = {**cols, "sql": fingerprint_sql(f"{project}.{dataset}.{table}", cols)}
    return plans


def dry_run_bytes(client, sql: str) -> int:
    """Bytes the query would process (a dry run bills nothing)."""
    from google.cloud import bigquery

    job = client.query(sql, job_config=bigquery.QueryJobConfig(dry_run=True,
                                                               use_query_cache=False))
    return int(job.total_bytes_processed or 0)


def snapshot(client, tables: list[str], exclude: set[str],
             plans: dict[str, dict] | None = None) -> dict:
    """Fingerprint each table. A table that cannot be read gets an `error`
    entry rather than stopping the snapshot. `plans` (from plan()) is
    reused when given, to save a second INFORMATION_SCHEMA query."""
    from google.cloud import bigquery

    result = {"project": client.project, "tables": {}}
    for t, p in (plans if plans is not None else plan(client, tables, exclude)).items():
        entry = {"table": t, "snapshot_at": datetime.now(timezone.utc).isoformat()}
        if "error" in p:
            result["tables"][t] = {**entry, "error": p["error"]}
            continue
        entry.update({k: p[k] for k in ("categorical_columns", "float_columns",
                                        "excluded_columns")})
        try:
            job = client.query(p["sql"], job_config=bigquery.QueryJobConfig(use_query_cache=False))
            row = next(iter(job.result()))
        except Exception as exc:
            result["tables"][t] = {**entry, "error": f"{type(exc).__name__}: {exc}"}
            continue
        entry.update({k: row[k] for k in VALUE_KEYS})
        entry["bytes_billed"] = int(getattr(job, "total_bytes_billed", 0) or 0)
        result["tables"][t] = entry
    return result


def compare(a: dict, b: dict) -> tuple[int, list[str]]:
    """Compare two snapshots. Returns (exit code, report lines)."""
    lines: list[str] = []
    hard = rounded = False
    ta, tb = a.get("tables", {}), b.get("tables", {})
    for t in sorted(set(ta) | set(tb)):
        if t not in ta or t not in tb:
            lines.append(f"{t}: DIFFERENT (present only in {'A' if t in ta else 'B'})")
            hard = True
            continue
        x, y = ta[t], tb[t]
        if "error" in x or "error" in y:
            lines.append(f"{t}: DIFFERENT (snapshot error: A={x.get('error')!r}, B={y.get('error')!r})")
            hard = True
            continue
        parts = []
        for key in ("categorical_columns", "float_columns"):
            if x.get(key) != y.get(key):
                parts.append(f"{key} changed")
                hard = True
        row_eq = x["row_count"] == y["row_count"]
        cat_eq = x["categorical_fingerprint"] == y["categorical_fingerprint"]
        if not x.get("float_columns") and not y.get("float_columns"):
            num_state = "n/a (no FLOAT64 columns)"
        elif x["rounded_numeric_fingerprint"] == y["rounded_numeric_fingerprint"]:
            num_state = "equal"
        else:
            num_state = "DIFFERENT"
            rounded = True
        hard = hard or not (row_eq and cat_eq)
        parts = [f"row_count {'equal' if row_eq else 'DIFFERENT'} ({x['row_count']} vs {y['row_count']})",
                 f"categorical {'equal' if cat_eq else 'DIFFERENT'}",
                 f"rounded_numeric {num_state}"] + parts
        lines.append(f"{t}: " + "; ".join(parts))
    if hard:
        return EXIT_DIFFERENT, lines
    if rounded:
        lines.append("WARNING: only rounded_numeric_fingerprint differs. A ninth-decimal "
                     "half-way value can round either way between rebuilds (TD-166); "
                     "check the FLOAT64 columns before treating this as a real change.")
        return EXIT_ROUNDED_ONLY, lines
    return EXIT_EQUAL, lines


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Read-only BigQuery table fingerprints (TD-178).")
    sub = parser.add_subparsers(dest="mode", required=True)
    s = sub.add_parser("snapshot", help="fingerprint tables and write JSON")
    s.add_argument("--tables", nargs="+", required=True, help="ds.table or project.ds.table")
    s.add_argument("--out", required=True, help="output JSON file")
    s.add_argument("--exclude-columns", default="",
                   help="comma-separated extra columns to leave out "
                        f"(always left out: {', '.join(DEFAULT_EXCLUDED_COLUMNS)}, TIMESTAMP columns)")
    c = sub.add_parser("compare", help="compare two snapshot files")
    c.add_argument("a")
    c.add_argument("b")
    return parser.parse_args(argv)


def exclusions(extra: str) -> set[str]:
    return set(DEFAULT_EXCLUDED_COLUMNS) | {c.strip() for c in extra.split(",") if c.strip()}


def main(argv=None, client=None) -> int:
    args = parse_args(argv)
    if args.mode == "compare":
        with open(args.a, encoding="utf-8") as fa, open(args.b, encoding="utf-8") as fb:
            code, lines = compare(json.load(fa), json.load(fb))
        print("\n".join(lines))
        print(f"exit {code}")
        return code
    client = client or make_client()
    snap = snapshot(client, args.tables, exclusions(args.exclude_columns))
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(snap, fh, indent=2, sort_keys=True)
    for t, e in snap["tables"].items():
        if "error" in e:
            print(f"{t}: ERROR {e['error']}")
        else:
            print(f"{t}: rows={e['row_count']} categorical={e['categorical_fingerprint']} "
                  f"rounded_numeric={e['rounded_numeric_fingerprint']} "
                  f"billed={e['bytes_billed']} bytes")
    print(f"wrote {args.out}")
    return EXIT_SNAPSHOT_ERROR if any("error" in e for e in snap["tables"].values()) else EXIT_EQUAL


if __name__ == "__main__":
    sys.exit(main())
