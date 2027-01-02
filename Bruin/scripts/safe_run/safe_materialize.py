"""
safe_materialize.py
===================
Cascade-safe materialization wrapper for the Bruin/BigQuery DAG (ADR-0012).

WHY THIS SCRIPT EXISTS
----------------------
ADR-0005's staleness check detects downstream tables built from upstream
state that has since changed. It detects; it does not prevent. On
2026-08-16 it fired with 6 new violations because a fix session the day
before rematerialized two upstream assets and rebuilt nothing below them --
the same partial-cascade shape ADR-0005 was written for (TD-38, TD-40,
TD-54), reintroduced by hand.

The failure was not cadence (the pipeline is not run often enough); it was
completeness inside one session. This wrapper closes that gap
mechanically:

    1. always `bruin run --downstream <asset>` -- never a bare
       single-asset run, so the cascade is not a thing a person or an
       agent has to remember;
    2. run the ADR-0005 staleness check in the same invocation, so the
       verdict arrives in the same minute rather than in tomorrow's
       06:00 UTC CI email.

This script is the only sanctioned way to materialize anything in this
repository. The daily CI staleness workflow stays exactly as it is, as a
backstop for anything that bypasses this script (a bare `bruin run`, a
direct `bq` DDL, a dashboard-side edit).

WHAT THIS SCRIPT DOES NOT DO
----------------------------
It does not prove correctness. The staleness check compares timestamps,
never contents (ADR-0005's own closing limitation). A green run here means
"everything declared-downstream was rebuilt after its upstream" -- not
"the numbers are right." Quality checks (`bruin run` executes `main` and
`checks` by default) and `pytest` remain separate obligations.

EXIT CODES
----------
    0  cascade succeeded and the staleness check passed
    1  staleness check reported NEW (non-allowlisted) violations
    2  staleness check hit an operational error (bruin/BigQuery/allowlist)
    3  refused before running anything (contract-bound asset in scope,
       or a usage/resolution error)
    4  `bruin run` failed; the staleness check was still run and its
       findings printed, but the run itself did not complete
    5  cascade and staleness check passed, but the post-run expiry guard
       could not confirm that every seed / BigQuery Python table in the
       cascade has no expiration (see "POST-RUN EXPIRY GUARD")
    6  staleness check found a monitored table or seed that doesn't exist
       (its own exit code 3, which here already means "refused"; TD-194)

POST-RUN EXPIRY GUARD
---------------------
Bruin v0.11.664 loads `bq.seed` and BigQuery-destination `python` assets
through a `_bruin_staging` table that carries a 24-hour expiration, and
the COPY into the final table keeps it: each such table is deleted by
BigQuery (`InternalTableExpired`) 24 hours after every load. `bq.sql`
tables are not affected. Confirmed 2026-11-30 (pilot on
features.detector_validation_v1: expirationTime = staging-table time +
24h). After every `bruin run`, this script therefore looks up every
`bq.seed` asset in the cascade, and every `python` asset whose connection
is a BigQuery connection in `.bruin.yml`, and clears any expiration it
finds. `python` assets on other connections (e.g. duckdb) are skipped. A
failure here is loud and sets exit 5, because a silently expiring table is
exactly the failure this guards against.

USAGE
-----
    # normal case -- one touched asset, full downstream cascade + check
    python Bruin/scripts/safe_run/safe_materialize.py \\
        Bruin/assets/intermediate/int.ooni_experiment_results.sql

    # several assets touched in one fix session (the 2026-08-16 case)
    python Bruin/scripts/safe_run/safe_materialize.py \\
        Bruin/assets/intermediate/int.ooni_experiment_results.sql \\
        Bruin/assets/staging/stg.google_transparency_requests.sql

    # see the blast radius and cost estimate, run nothing
    python Bruin/scripts/safe_run/safe_materialize.py --dry-run <asset>

    # also fingerprint every cascade table before and after (TD-178; off by
    # default, informational, never changes the exit code; prints its own
    # dry-run cost first -- it reads every fingerprinted column twice)
    python Bruin/scripts/safe_run/safe_materialize.py --fingerprint <asset>

    # pass flags through to bruin (everything after -- is forwarded)
    python Bruin/scripts/safe_run/safe_materialize.py <asset> -- --var country="Kenya"
"""

import argparse
import json
import logging
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
PIPELINE_DIR = SCRIPT_DIR.parents[1]  # Bruin/
BRUIN_CONFIG = PIPELINE_DIR.parent / ".bruin.yml"  # repo root
STALENESS_DIR = SCRIPT_DIR.parent / "staleness_check"
STALENESS_SCRIPT = STALENESS_DIR / "check_materialization_staleness.py"

sys.path.insert(0, str(STALENESS_DIR))
sys.path.insert(0, str(PIPELINE_DIR.parent / "scripts"))

from ooni_file_list import (  # noqa: E402
    BASE_TABLE_GIB,
    growth,
    read_file_list,
    released_files,
)

# Reused, not reimplemented: one parser of `bruin internal parse-pipeline`
# output, with one defensive shape check, in one place.
from check_materialization_staleness import (  # noqa: E402
    EXIT_MISSING_TABLE as STALENESS_EXIT_MISSING_TABLE,
    parse_pipeline,
)

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s",
                    stream=sys.stdout)
log = logging.getLogger("safe_materialize")

EXIT_OK = 0
EXIT_NEW_STALENESS = 1
EXIT_OPERATIONAL = 2
EXIT_REFUSED = 3
EXIT_BRUIN_FAILED = 4
EXIT_EXPIRY_GUARD_FAILED = 5
EXIT_MISSING_TABLE = 6

# Assets that must not be reached by an ordinary --downstream cascade,
# with the remediation for each. Keyed by declared asset name. Empty since
# the only entry (a merge-strategy asset under a one-week execution
# contract) was archived to Archive/acled-pipeline/ in November 2026; the
# mechanism is kept for any future asset with the same constraint.
CONTRACT_BOUND_ASSETS: dict[str, str] = {}

# TD-100/ADR-0013 (steps 1-4): a printed reminder, not a gate -- verified
# live (2026-08-20) that the published verdict table's own dependency chain
# is stg.ooni_measurement_summary -> int.ooni_measurement_verdicts_candidate
# -> int.ooni_measurement_verdicts_confirmed_guard / int.ooni_measurement_
# verdicts. A cascade that reaches ANY of these -- as a root or via
# downstream closure -- has touched the layer the agreement-check harness
# (Bruin/scripts/agreement_check/) exists to validate against OONI's own
# live data.
OONI_VERDICT_LAYER_ASSETS = {
    "stg.ooni_measurement_summary",
    "int.ooni_measurement_verdicts_candidate",
    "int.ooni_measurement_verdicts_confirmed_guard",
    "int.ooni_measurement_verdicts",
}

# TD-169: the cost estimate is a BigQuery dry run of each rendered asset
# (estimate_asset). This table is only the FALLBACK, used when an asset
# cannot be dry-run to a trustworthy figure: its dry run is a LOWER_BOUND
# (an EXTERNAL source, so BigQuery cannot know the bytes), or `bruin render`
# or the dry run failed. Values are measured billed GiB per rebuild
# (INFORMATION_SCHEMA.JOBS_BY_PROJECT, on-demand us-central1 at $6.25/TiB).
# Each entry names its source; an asset not listed here and not dry-runnable
# is reported as "not estimated", never as zero.
MEASURED_REBUILD_GIB = {
    # Reads an EXTERNAL Parquet table, so its dry run is LOWER_BOUND 0.
    # Last real rebuild billed 61.47 GiB (job of 2026-07-06).
    "stg.ooni_measurements": BASE_TABLE_GIB,
    # The dry run covers it (UPPER_BOUND, equal to the real bytes); kept in
    # case render fails. Billed 20.26 GiB in the 2026-11-23 cascade and
    # again on 2026-12-02 (TD-168 found no output-neutral way to cut it).
    "int.ooni_zero_accuracy_measurements": 20.3,
}
USD_PER_TIB = 6.25
MIB = 1024 ** 2
GIB = 1024 ** 3
# BigQuery bills at least 10 MiB per table a query references.
MIN_BILLED_BYTES_PER_TABLE = 10 * MIB
DRY_RUN_TIMEOUT_S = 120
ESTIMATE_WORKERS = 4


def fmt_bytes(n: float) -> str:
    """GiB to one decimal at or above 1 GiB; MiB to one decimal below."""
    return f"{n / GIB:.1f} GiB" if n >= GIB else f"{n / MIB:.1f} MiB"


@dataclass
class Estimate:
    """One asset's cost estimate. billed_bytes is None when not estimated."""
    billed_bytes: float | None
    method: str  # "dry run" | "fallback" | "not estimated"
    note: str = ""
    upper_bound: bool = False


ERROR_REASON_MAX_CHARS = 200


def error_reason(proc: subprocess.CompletedProcess) -> str:
    """The reason a subprocess failed, for a fallback note (TD-173).

    Takes stderr, or stdout if stderr is empty: `bq query --dry_run
    --format=json` writes its error to stdout and nothing to stderr. bq also
    wraps a long error across lines, splitting the reason from its first
    line, so the stream's non-empty lines are joined with spaces, then cut
    to ERROR_REASON_MAX_CHARS.
    """
    for stream in (proc.stderr, proc.stdout):
        lines = [ln.strip() for ln in (stream or "").splitlines() if ln.strip()]
        if lines:
            return " ".join(lines)[:ERROR_REASON_MAX_CHARS]
    return f"no error output (exit {proc.returncode})"


def dry_run_sql(sql: str) -> dict:
    """Dry-run a query through the bq CLI; return statistics.query. Bills 0.

    Raises RuntimeError on any failure (the caller falls back).
    """
    proc = subprocess.run(
        ["bq", "query", "--use_legacy_sql=false", "--dry_run", "--format=json"],
        input=sql, capture_output=True, text=True, timeout=DRY_RUN_TIMEOUT_S,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"bq dry run failed: {error_reason(proc)}")
    try:
        return json.loads(proc.stdout)["statistics"]["query"]
    except (ValueError, KeyError, TypeError) as exc:
        raise RuntimeError(f"unreadable bq dry-run output: {exc}") from exc


def measured_gib(name: str) -> tuple[float, str]:
    """A measured figure and how to describe it.

    Both figures were measured with one OONI file attached. They grow with the
    released files in Bruin/config/ooni_files.json.
    """
    try:
        factor = growth(released_files(read_file_list()))
    except Exception as exc:  # the estimate must never block a run
        log.warning("the list of OONI files can't be read (%s); the figure for %s is the "
                    "one measured with a single file and may be too low", exc, name)
        factor = 1.0
    text = "measured figure" if factor == 1 else f"measured figure x {factor:.2f} for the files added since"
    return MEASURED_REBUILD_GIB[name] * factor, text


def _fallback(name: str, reason: str) -> Estimate:
    if name in MEASURED_REBUILD_GIB:
        gib, text = measured_gib(name)
        return Estimate(gib * GIB, "fallback", f"{text}; {reason}")
    return Estimate(None, "not estimated", reason)


def estimate_asset(asset: dict) -> Estimate:
    """Estimate one asset's billed bytes per rebuild. Never raises."""
    name = asset.get("name", "?")
    try:
        mat = (asset.get("materialization") or {}).get("type")
        if asset.get("type") != "bq.sql":
            return Estimate(None, "not estimated", f"non-SQL: {asset.get('type')} asset")
        if mat != "table":
            return Estimate(None, "not estimated", "non-SQL: no table materialization")
        path = (asset.get("executable_file") or {}).get("path")
        if not path:
            return _fallback(name, "no asset file path")
        try:
            rendered = subprocess.run(
                ["bruin", "render", str(path)], cwd=str(PIPELINE_DIR),
                capture_output=True, text=True, timeout=DRY_RUN_TIMEOUT_S,
            )
            if rendered.returncode != 0 or not rendered.stdout.strip():
                raise RuntimeError(f"bruin render failed: {error_reason(rendered)}")
            stats = dry_run_sql(rendered.stdout)
            accuracy = stats.get("totalBytesProcessedAccuracy")
            if accuracy == "LOWER_BOUND":
                return _fallback(name, "dry run is a LOWER_BOUND (external source)")
            processed = int(stats["totalBytesProcessed"])
            tables = len(stats.get("referencedTables") or [])
        except (RuntimeError, OSError, subprocess.SubprocessError, ValueError, KeyError) as exc:
            return _fallback(name, f"dry run unavailable ({exc})")
        billed = max(processed, MIN_BILLED_BYTES_PER_TABLE * tables)
        return Estimate(billed, "dry run", f"{tables} table(s) referenced",
                        upper_bound=accuracy == "UPPER_BOUND")
    except Exception as exc:  # the estimate must never block a run
        log.warning("cost estimate for %s failed: %s", name, exc)
        return _fallback(name, f"estimate error ({exc})")


def estimate_scope(assets: list[dict], names: set[str]) -> dict[str, Estimate]:
    """Estimate every asset in scope, a few at a time. Never raises."""
    by_name = {a["name"]: a for a in assets}
    todo = sorted(names)
    try:
        with ThreadPoolExecutor(max_workers=ESTIMATE_WORKERS) as pool:
            results = list(pool.map(lambda n: estimate_asset(by_name.get(n, {"name": n})), todo))
        return dict(zip(todo, results))
    except Exception as exc:
        log.warning("cost estimate failed (%s); falling back to measured figures", exc)
        return {n: _fallback(n, f"estimate error ({exc})") for n in todo}


def read_asset_name(path: Path) -> str:
    """Extract the declared `name:` from an asset file's @bruin header.

    The terminator is matched as `@bruin */` or `@bruin \"\"\"`, not a bare
    `@bruin`: an asset's description prose can contain the literal string
    "@bruin" (e.g. "this asset's @bruin header"), and a naive non-greedy
    match to the next bare "@bruin" would truncate the header before
    `depends:`. The terminator-aware regex skips such false matches and
    resolves the real header (verified 2026-08-16 against an asset, since
    archived, whose description contained that string).
    """
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        log.error("cannot read asset file %s: %s", path, exc)
        sys.exit(EXIT_REFUSED)
    if path.name.endswith((".asset.yml", ".asset.yaml")):
        # YAML assets (e.g. bq.seed) have no @bruin header; the name is the
        # top-level `name:` line. Stdlib only. A seed has no SQL body, so
        # there is no query to audit ("seed asset: no query to audit").
        yml_name = re.search(r"^name:\s*(\S+)\s*$", text, re.M)
        if not yml_name:
            log.error("YAML asset %s declares no top-level name:", path)
            sys.exit(EXIT_REFUSED)
        return yml_name.group(1).strip("\"'")
    header = re.search(r'@bruin(.*?)@bruin\s*(?:\*/|""")', text, re.S)
    if not header:
        log.error("no @bruin header found in %s", path)
        sys.exit(EXIT_REFUSED)
    name = re.search(r"^name:\s*(\S+)", header.group(1), re.M)
    if not name:
        log.error("@bruin header in %s declares no name:", path)
        sys.exit(EXIT_REFUSED)
    return name.group(1)


def build_children(assets: list[dict]) -> dict[str, list[str]]:
    """Invert the declared dependency graph: upstream -> [downstream...]."""
    children: dict[str, list[str]] = {}
    for asset in assets:
        for up in asset.get("upstreams") or []:
            if up.get("type") != "asset":
                continue
            children.setdefault(up["value"], []).append(asset["name"])
    return children


def downstream_closure(children: dict[str, list[str]], root: str) -> set[str]:
    """Every asset transitively downstream of root (root excluded)."""
    seen: set[str] = set()
    stack = [root]
    while stack:
        for child in children.get(stack.pop(), []):
            if child not in seen:
                seen.add(child)
                stack.append(child)
    return seen


def dedupe_roots(roots: list[str], children: dict[str, list[str]]) -> list[str]:
    """Drop any root already covered by another root's cascade.

    A fix session that touched both an asset and something below it should
    run one cascade from the higher asset, not two overlapping ones.
    """
    keep = []
    for candidate in roots:
        covered_by = [
            other for other in roots
            if other != candidate and candidate in downstream_closure(children, other)
        ]
        if covered_by:
            log.info(
                "skipping %s as a starting point -- already inside the cascade from %s",
                candidate, ", ".join(sorted(covered_by)),
            )
        else:
            keep.append(candidate)
    return keep


def describe_scope(names: set[str], estimates: dict[str, Estimate] | None = None) -> str:
    """Human-readable cost/scope note for a set of assets to be rebuilt."""
    if estimates is None:
        estimates = {n: _fallback(n, "no dry run attempted") for n in names}
    lines = [f"    {len(names)} asset(s) will be rebuilt (bruin decides execution order)"]
    total = 0.0
    n_est = 0
    for name in sorted(names):
        est = estimates.get(name) or _fallback(name, "no estimate")
        if est.billed_bytes is None:
            lines.append(f"      - {name}  not estimated ({est.note})")
            continue
        n_est += 1
        total += est.billed_bytes
        bound = "<= " if est.upper_bound else ""
        detail = f"{est.method}: {est.note}" if est.method == "fallback" else est.method
        lines.append(f"      - {name}  {bound}{fmt_bytes(est.billed_bytes)}  [{detail}]")
    usd = total / 1024 ** 4 * USD_PER_TIB
    lines.append(
        f"    estimated billed scan: {fmt_bytes(total)} (~${usd:.2f} at "
        f"${USD_PER_TIB}/TiB on-demand) across {n_est} of {len(names)} asset(s); "
        f"{len(names) - n_est} not estimated and not counted. Dry-run figures "
        f"include BigQuery's 10 MiB minimum per referenced table; '<=' marks "
        f"an upper bound."
    )
    return "\n".join(lines)


def check_contract_bound(names: set[str], allow: bool) -> None:
    hits = sorted(names & set(CONTRACT_BOUND_ASSETS))
    if not hits:
        return
    for name in hits:
        log.error("REFUSING: %s is in the cascade.\n        %s",
                  name, CONTRACT_BOUND_ASSETS[name])
    if allow:
        log.warning(
            "--allow-contract-bound was passed: proceeding anyway. Expect the "
            "precondition check to fail and the cascade to stop there."
        )
        return
    log.error(
        "Nothing has been run. Re-invoke with --allow-contract-bound only if "
        "you have read the remediation above and intend the cascade to stop."
    )
    sys.exit(EXIT_REFUSED)


def check_ooni_verdict_reminder(names: set[str]) -> None:
    hits = sorted(names & OONI_VERDICT_LAYER_ASSETS)
    if not hits:
        return
    log.info(
        "REMINDER: this cascade touches CLIO's OONI verdict layer (%s). "
        "Consider dispatching ooni-agreement-check.yml (or running "
        "Bruin/scripts/agreement_check/ooni_agreement_check.py locally) to "
        "confirm classifications still agree with OONI's own live data "
        "(TD-100/ADR-0013). Also consider running --mode refresh-panel "
        "(--all, or --test-type X to scope it) afterwards: this cascade may "
        "have changed CLIO's own verdict for one or more of the 144 fixed "
        "panel entries, and check_panel()'s CLIO-side regression check only "
        "trusts a panel entry that was refreshed at or after the verdict "
        "table's last change -- after this cascade an un-refreshed panel is "
        "reported as stale (exit 6), not silently wrong (TD-124, TD-194).",
        ", ".join(hits),
    )


def run_bruin(asset_path: Path, passthrough: list[str]) -> int:
    """Invoke `bruin run --downstream <asset>`, streaming output live.

    Output is deliberately NOT captured: a cascade can take minutes and
    the operator needs to see per-asset progress as it happens.
    """
    cmd = ["bruin", "run", "--downstream", str(asset_path), *passthrough]
    log.info("running: %s   (cwd=%s)", " ".join(cmd), PIPELINE_DIR)
    started = time.monotonic()
    try:
        proc = subprocess.run(cmd, cwd=str(PIPELINE_DIR))
    except FileNotFoundError:
        log.error("bruin CLI not found on PATH")
        sys.exit(EXIT_OPERATIONAL)
    log.info("bruin exited %d after %.0fs", proc.returncode, time.monotonic() - started)
    return proc.returncode


def run_staleness_check() -> int:
    log.info("running ADR-0005 staleness check (%s)", STALENESS_SCRIPT.name)
    proc = subprocess.run([sys.executable, str(STALENESS_SCRIPT)])
    return proc.returncode


def bigquery_connection_names(config_path: Path = BRUIN_CONFIG) -> set[str]:
    """Names (never values) of every google_cloud_platform connection in
    `.bruin.yml`. PyYAML is imported here, not at module level, so the unit
    tests and the CI test job do not need it."""
    import yaml

    with open(config_path, encoding="utf-8") as fh:
        config = yaml.safe_load(fh) or {}
    names: set[str] = set()
    for env in (config.get("environments") or {}).values():
        for conn in ((env or {}).get("connections") or {}).get("google_cloud_platform") or []:
            if conn.get("name"):
                names.add(conn["name"])
    return names


def expiry_guard_targets(assets: list[dict], scope: set[str],
                         bq_connections: set[str]) -> tuple[list[str], list[str]]:
    """Split the cascade's seed/Python assets into (BigQuery tables to guard,
    Python assets skipped because their connection is not BigQuery)."""
    targets, skipped = [], []
    for asset in assets:
        name = asset["name"]
        if name not in scope:
            continue
        if asset["type"] == "bq.seed":
            targets.append(name)
        elif asset["type"] == "python":
            if (asset.get("connection") or "") in bq_connections:
                targets.append(name)
            else:
                skipped.append(name)
    return sorted(targets), sorted(skipped)


def clear_table_expiries(client, targets: list[str], dry_run: bool) -> bool:
    """Clear `expires` on each target table. Returns False if any lookup or
    update failed (the caller turns that into a loud non-zero exit)."""
    ok = True
    for name in targets:
        table_id = f"{client.project}.{name}"
        try:
            table = client.get_table(table_id)
        except Exception as exc:  # NotFound included: after a run it should exist
            if dry_run:
                log.info("expiry guard (dry-run): %s not readable now (%s); "
                         "it will be checked after the real run", name,
                         type(exc).__name__)
                continue
            log.warning("WARNING: expiry guard could not read %s: %s", table_id, exc)
            ok = False
            continue
        if table.expires is None:
            log.info("expiry guard: %s has no expiration -- left alone", name)
            continue
        if dry_run:
            log.info("expiry guard (dry-run): would clear expiration %s on %s",
                     table.expires.isoformat(), name)
            continue
        old = table.expires
        table.expires = None
        try:
            client.update_table(table, ["expires"])
        except Exception as exc:
            log.warning("WARNING: expiry guard could not clear expiration %s on "
                        "%s: %s", old.isoformat(), table_id, exc)
            ok = False
            continue
        log.info("expiry guard: CLEARED expiration %s on %s", old.isoformat(), name)
    return ok


def run_expiry_guard(assets: list[dict], scope: set[str], dry_run: bool,
                     client=None, bq_connections: set[str] | None = None) -> bool:
    """Post-run guard (see module docstring). Never raises: any failure is
    logged as a loud WARNING and reported as False."""
    try:
        if bq_connections is None:
            bq_connections = bigquery_connection_names()
        targets, skipped = expiry_guard_targets(assets, scope, bq_connections)
        for name in skipped:
            log.info("expiry guard: skipping %s (python asset on a non-BigQuery "
                     "connection)", name)
        if not targets:
            return True
        if client is None:
            from google.cloud import bigquery

            client = bigquery.Client(project=os.environ.get("GOOGLE_CLOUD_PROJECT")
                                     or os.environ.get("GCP_PROJECT_ID"))
        ok = clear_table_expiries(client, targets, dry_run)
    except Exception as exc:
        log.warning("WARNING: expiry guard failed: %s", exc)
        ok = False
    if not ok:
        log.warning(
            "WARNING: the expiry guard could not confirm that every seed / "
            "BigQuery Python table in this cascade has no expiration. Such a "
            "table is deleted by BigQuery 24h after its load. Check with `bq "
            "show` and clear by hand with `bq update --expiration 0 "
            "<project>:<dataset.table>`."
        )
    return ok


def fingerprint_targets(assets: list[dict], scope: set[str]) -> list[str]:
    """Tables in the cascade that --fingerprint snapshots: bq.sql assets
    materialized as tables, and bq.seed assets."""
    return sorted(
        a["name"] for a in assets
        if a["name"] in scope and (
            a.get("type") == "bq.seed"
            or (a.get("type") == "bq.sql"
                and (a.get("materialization") or {}).get("type") == "table")))


def fingerprint_snapshot(tables: list[str], label: str, client=None,
                         estimate_only: bool = False) -> dict | None:
    """--fingerprint hook (TD-178): print the dry-run cost, then snapshot
    (unless estimate_only). Never raises; returns None if no snapshot."""
    try:
        sys.path.insert(0, str(SCRIPT_DIR.parent / "fingerprint"))
        import fingerprint_tables as ft

        client = client or ft.make_client()
        exclude = set(ft.DEFAULT_EXCLUDED_COLUMNS)
        plans = ft.plan(client, tables, exclude)
        est = sum(max(ft.dry_run_bytes(client, p["sql"]), MIN_BILLED_BYTES_PER_TABLE)
                  for p in plans.values() if "sql" in p)
        log.info("fingerprint (%s): %d table(s), dry-run estimate %s billed per snapshot "
                 "(before + after = twice that)", label, len(tables), fmt_bytes(est))
        if estimate_only:
            return None
        return ft.snapshot(client, tables, exclude, plans=plans)
    except Exception as exc:
        log.warning("fingerprint (%s) failed: %s", label, exc)
        return None


def fingerprint_report(before: dict | None, after: dict | None) -> None:
    """Print the before/after compare. Informational only: never raises,
    never changes the exit code."""
    if before is None or after is None:
        log.warning("fingerprint: no compare (a snapshot is missing)")
        return
    try:
        sys.path.insert(0, str(SCRIPT_DIR.parent / "fingerprint"))
        import fingerprint_tables as ft

        code, lines = ft.compare(before, after)
        log.info("fingerprint compare (before -> after), compare exit %d:\n%s",
                 code, "\n".join(lines))
    except Exception as exc:
        log.warning("fingerprint compare failed: %s", exc)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Cascade-safe materialization wrapper (ADR-0012): always "
                    "runs bruin run --downstream, then the ADR-0005 staleness "
                    "check.",
        epilog="Anything after `--` is passed through to bruin verbatim "
               "(e.g. -- --var country=\"Kenya\").",
    )
    parser.add_argument("assets", nargs="+", type=Path,
                        help="path(s) to the asset file(s) that were changed")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the cascade scope and cost estimate, run nothing")
    parser.add_argument("--allow-contract-bound", action="store_true",
                        help="proceed even though a contract-bound asset is in "
                             "the cascade (see CONTRACT_BOUND_ASSETS)")
    parser.add_argument("--fingerprint", action="store_true",
                        help="snapshot every table in the cascade before and after "
                             "the run and print the compare (TD-178). Off by default. "
                             "Costs a full read of every fingerprinted column, twice: "
                             "a cascade that includes stg.ooni_measurements bills over "
                             "100 GiB. The dry-run estimate is printed first; with "
                             "--dry-run only the estimate is printed.")
    # argparse cannot host two greedy positional lists, so the bruin
    # passthrough is split off manually on the first bare "--".
    argv = sys.argv[1:]
    if "--" in argv:
        cut = argv.index("--")
        argv, passthrough = argv[:cut], argv[cut + 1:]
    else:
        passthrough = []
    args = parser.parse_args(argv)
    args.passthrough = passthrough
    return args


def main() -> int:
    args = parse_args()
    passthrough = list(args.passthrough)

    paths = []
    for raw in args.assets:
        path = raw if raw.is_absolute() else Path.cwd() / raw
        if not path.exists():
            log.error("asset file not found: %s", raw)
            return EXIT_REFUSED
        paths.append(path.resolve())

    by_name = {read_asset_name(p): p for p in paths}
    assets = parse_pipeline(PIPELINE_DIR)
    known = {a["name"] for a in assets}
    for name in by_name:
        if name not in known:
            log.error("asset %s is not in the parsed pipeline at %s", name, PIPELINE_DIR)
            return EXIT_REFUSED

    children = build_children(assets)
    roots = dedupe_roots(list(by_name), children)

    scope: set[str] = set()
    for root in roots:
        scope |= {root} | downstream_closure(children, root)

    log.info("cascade plan: %d starting asset(s) -> %d asset(s) total\n%s",
             len(roots), len(scope), describe_scope(scope, estimate_scope(assets, scope)))

    check_contract_bound(scope, args.allow_contract_bound)
    check_ooni_verdict_reminder(scope)

    fp_tables = fingerprint_targets(assets, scope) if args.fingerprint else []

    if args.dry_run:
        guard_ok = run_expiry_guard(assets, scope, dry_run=True)
        if fp_tables:
            fingerprint_snapshot(fp_tables, "estimate only", estimate_only=True)
        log.info("--dry-run: nothing was executed.")
        return EXIT_OK if guard_ok else EXIT_EXPIRY_GUARD_FAILED

    fp_before = fingerprint_snapshot(fp_tables, "before") if fp_tables else None

    failed = []
    for root in roots:
        rc = run_bruin(by_name[root], passthrough)
        if rc != 0:
            failed.append((root, rc))
            log.error(
                "bruin run --downstream %s failed (exit %d). Assets below the "
                "failure point were NOT rebuilt. Resume with `bruin run "
                "--continue` from %s (works only if no asset dependency "
                "changed since), or re-invoke this script once the cause is "
                "fixed. Running the staleness check anyway -- a partial "
                "cascade is exactly when its report is most useful.",
                by_name[root], rc, PIPELINE_DIR,
            )
            break

    # Runs even after a failed bruin run: a seed loaded before the failure
    # point still carries the 24h expiry.
    guard_ok = run_expiry_guard(assets, scope, dry_run=False)

    staleness_rc = run_staleness_check()

    if fp_tables:  # informational only: never changes the exit code
        fingerprint_report(fp_before, fingerprint_snapshot(fp_tables, "after"))

    if failed:
        log.error("RESULT: cascade INCOMPLETE (bruin failed on %s); "
                  "staleness check exited %d.", failed[0][0], staleness_rc)
        return EXIT_BRUIN_FAILED
    if staleness_rc == EXIT_OK and not guard_ok:
        log.error("RESULT: cascade complete and staleness check PASS, but the "
                  "expiry guard FAILED (see WARNING above).")
        return EXIT_EXPIRY_GUARD_FAILED
    if staleness_rc == EXIT_OK:
        log.info(
            "RESULT: cascade complete, staleness check PASS. This proves every "
            "declared-downstream table was rebuilt after its upstream -- it "
            "does not prove the numbers are right. Run the test suite "
            "(RUN_BIGQUERY_TESTS=1 pytest) and `bruin validate` before "
            "reporting the work done."
        )
        return EXIT_OK
    log.error("RESULT: cascade complete, but the staleness check exited %d "
              "(1 = new violations, 2 = operational error, 3 = missing table).",
              staleness_rc)
    if staleness_rc == STALENESS_EXIT_MISSING_TABLE:
        return EXIT_MISSING_TABLE
    return staleness_rc


if __name__ == "__main__":
    sys.exit(main())
