"""Build the OONI check-coverage grid from this repository.

Reads the @bruin headers of every asset under Bruin/assets and the offline
tests under tests/, and decides, for each OONI asset and each of six
data-quality dimensions, the strongest kind of check that EXISTS:

    auto    runs by itself on every Bruin build or CI run
    manual  exists, but someone has to start it (agreement check, live tests)
    record  a table records the value, with no threshold
    none    no check exists

This reports check coverage, not data quality: it says nothing about whether
any check passes.

Usage (from the repository root):
    python Bruin/scripts/check_coverage/build_check_grid.py > grid.json
"""

from __future__ import annotations

import ast
import glob
import json
import os
import re
import sys

import yaml

DIMENSIONS = ["completeness", "uniqueness", "validity", "accuracy", "consistency", "timeliness"]
LEVEL_RANK = {"auto": 3, "manual": 2, "record": 1, "none": 0}
LAYER_ORDER = ["ingest", "reference", "staging", "intermediate", "marts", "features", "intelligence", "reporting"]

# Assets outside the OONI scope: takedown sources, helper UDFs, and the two
# validation scripts (which are checks themselves).
SCOPE_OUT = re.compile(r"google|lumen|takedown|udf_|validate_")

# Assets covered by the manual agreement check against OONI's own scorer.
# Kept equal to OONI_VERDICT_LAYER_ASSETS in Bruin/scripts/safe_run/safe_materialize.py
# (a test asserts this).
VERDICT_LAYER = {
    "stg.ooni_measurement_summary",
    "int.ooni_measurement_verdicts_candidate",
    "int.ooni_measurement_verdicts_confirmed_guard",
    "int.ooni_measurement_verdicts",
}

# Tables read by the live BigQuery tests (TD-177 dry-run pricing, 2026-12-03:
# referenced_tables of each live test's query). Live tests run only in the
# manual "Live BigQuery Tests" workflow, so they count as manual.
LIVE_DEFAULT = {
    "int.ooni_experiment_results",
    "int.ooni_measurement_verdicts",
    "stg.ooni_measurement_summary",
    "marts.dim_tls_failure_evidence",
    "stg.ooni_tls_observations",
    "int.ooni_receive_time",
    "marts.fact_ooni_censorship_signals",
}
LIVE_EXPENSIVE_ONLY = {"int.ooni_zero_accuracy_measurements"}

# Schema and metric contracts enforced by the validation assets.
CONTRACTS = {
    "intelligence.protocol_signal_regimes": "validate_ooni_intelligence_contracts",
    "intelligence.protocol_lag_relationships": "validate_ooni_intelligence_contracts",
    "intelligence.protocol_relationships": "validate_ooni_intelligence_contracts",
    "features.protocol_daily_signals": "validate_protocol_daily_signals",
}

# Custom checks that encode a classification or rule constraint (validity).
RULE_CHECK = re.compile(r"never_blocking|failure_rate|archive_hour|adopted_rules|date_rules|matches_sql_literals")

DATASET_LAYER = {
    "raw": "ingest",
    "load": "ingest",
    "stg": "staging",
    "int": "intermediate",
    "marts": "marts",
    "features": "features",
    "intelligence": "intelligence",
    "reporting": "reporting",
}


def _header(path: str) -> dict:
    text = open(path, encoding="utf-8").read()
    match = re.search(r"/\*\s*@bruin(.*?)@bruin\s*\*/", text, re.S) or re.search(
        r'"""\s*@bruin(.*?)@bruin\s*"""', text, re.S
    )
    return yaml.safe_load(match.group(1)) if match else yaml.safe_load(text)


def _dep_name(dep) -> str:
    return dep if isinstance(dep, str) else dep["name"]


def load_assets(root: str = ".") -> dict:
    assets = {}
    for path in sorted(glob.glob(os.path.join(root, "Bruin/assets/**/*"), recursive=True)):
        if os.path.isdir(path) or not path.endswith((".sql", ".py", ".yml", ".yaml")):
            continue
        header = _header(path)
        if header and header.get("name") and not SCOPE_OUT.search(header["name"]):
            assets[header["name"]] = header
    return assets


def static_test_refs(assets: dict, root: str = ".") -> dict:
    """Map asset name -> offline test files that name it.

    A test file counts when it has at least one test function without the
    requires_bigquery marker, and the asset's table name appears in that
    function or in the module code before the first function.
    """
    refs: dict[str, set] = {}
    for path in sorted(glob.glob(os.path.join(root, "tests/*.py"))):
        source = open(path, encoding="utf-8").read()
        preamble = source.split("def ", 1)[0]
        for node in ast.walk(ast.parse(source)):
            if not (isinstance(node, ast.FunctionDef) and node.name.startswith("test")):
                continue
            if any("requires_bigquery" in ast.unparse(d) for d in node.decorator_list):
                continue
            body = ast.get_source_segment(source, node) or ""
            for name in assets:
                short = re.escape(name.split(".", 1)[1])
                if re.search(r"\b" + short + r"\b", body) or re.search(r"\b" + short + r"\b", preamble):
                    refs.setdefault(name, set()).add(os.path.basename(path))
    return refs


def _layer(name: str, header: dict) -> str:
    if header.get("type") == "bq.seed":
        return "reference"
    return DATASET_LAYER[name.split(".")[0]]


def _kind(header: dict) -> str:
    materialization = (header.get("materialization") or {}).get("type")
    if header.get("type") == "bq.sql":
        return "table" if materialization == "table" else "view"
    return {"python": "script", "bq.seed": "seed"}[header["type"]]


def build_grid(root: str = ".") -> list[dict]:
    assets = load_assets(root)
    static_refs = static_test_refs(assets, root)
    rows = []
    for name, header in assets.items():
        columns = {
            c["name"]: [(x.get("name") if isinstance(x, dict) else x) for x in (c.get("checks") or [])]
            for c in (header.get("columns") or [])
        }
        custom = [x["name"] for x in (header.get("custom_checks") or [])]
        materialization = (header.get("materialization") or {}).get("type")
        depends = [_dep_name(d) for d in (header.get("depends") or [])]
        found = {d: [] for d in DIMENSIONS}

        not_null = [c for c, checks in columns.items() if "not_null" in checks]
        if not_null:
            found["completeness"].append(("auto", "not_null on " + ", ".join(not_null)))
        if any("dormant" in c for c in custom):
            found["completeness"].append(("auto", "dormant-test tripwire"))
        if name == "int.ooni_measurement_verdicts":
            found["completeness"].append(
                ("record", "weekly volume per test and network in features.ooni_coverage_weekly, no floor set")
            )

        unique = [c for c, checks in columns.items() if "unique" in checks]
        if unique:
            found["uniqueness"].append(("auto", "unique on " + ", ".join(unique)))
        for c in custom:
            if c.startswith("one_row_per"):
                found["uniqueness"].append(("auto", c))
        if name in CONTRACTS:
            found["uniqueness"].append(("auto", "contract " + CONTRACTS[name]))

        accepted = [c for c, checks in columns.items() if "accepted_values" in checks]
        if accepted:
            found["validity"].append(("auto", "accepted_values on " + ", ".join(accepted)))
        for c in custom:
            if RULE_CHECK.search(c):
                found["validity"].append(("auto", c))
        if name in static_refs:
            found["validity"].append(("auto", "offline tests in CI: " + ", ".join(sorted(static_refs[name]))))

        if name in VERDICT_LAYER:
            found["accuracy"].append(("manual", "agreement check against OONI's own scorer"))
        if any("recount" in c for c in custom):
            found["accuracy"].append(("auto", "independent recount check"))
        if name in LIVE_DEFAULT:
            found["accuracy"].append(("manual", "live BigQuery tests (manual workflow)"))
        if name in LIVE_EXPENSIVE_ONLY:
            found["accuracy"].append(("manual", "live BigQuery tests, expensive set only"))

        # The staleness guard compares a table with the tables it is built
        # from, so it only covers a table with at least one upstream table.
        upstream = [d for d in depends if d in assets and assets[d].get("type") in ("bq.sql", "bq.seed")]
        if header.get("type") == "bq.sql" and materialization == "table" and upstream:
            found["consistency"].append(
                ("auto", "staleness guard against " + ", ".join(upstream) + " (daily, and after every rebuild)")
            )
        if name in CONTRACTS:
            found["consistency"].append(("auto", "schema and metric contract"))

        if name == "stg.ooni_measurement_summary":
            found["timeliness"].append(
                ("record", "latest date per country and test in reporting.ooni_data_freshness, no threshold")
            )

        row = {
            "asset": name,
            "layer": _layer(name, header),
            "kind": _kind(header),
            "depends": ";".join(d for d in depends if d in assets),
        }
        for dim, items in found.items():
            row[dim] = max((level for level, _ in items), key=LEVEL_RANK.get, default="none")
            row[dim + "_detail"] = "; ".join(f"{level}: {text}" for level, text in items) or "none"
        row["dimensions_automatic"] = sum(1 for d in DIMENSIONS if row[d] == "auto")
        rows.append(row)
    rows.sort(key=lambda r: (LAYER_ORDER.index(r["layer"]), r["asset"]))
    return rows


if __name__ == "__main__":
    json.dump(build_grid("."), sys.stdout, indent=1)
    sys.stdout.write("\n")
