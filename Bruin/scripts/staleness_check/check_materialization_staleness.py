"""
check_materialization_staleness.py
===================================
Materialization-staleness guardrail for the Bruin/BigQuery DAG (ADR-0005).

WHY THIS SCRIPT EXISTS
----------------------
This project has now hit the same failure category three separate times
(TD-38, TD-40, TD-54): an asset's *definition* or *upstream data* changes,
but a downstream table that depends on it is not rematerialized, leaving the
live warehouse in a silently inconsistent state -- downstream tables built
from upstream state that no longer exists. Bruin's DAG guarantees ordering
*within* a run, but nothing detects a partial cascade *between* runs.

This script makes that state visible and CI-enforceable:

    For every dependency edge (A depends on B) where both A and B are
    BigQuery table materializations, if B's build time is newer than
    A's, then A was built from a version of B that has since been
    replaced -- A is stale relative to its own declared input.

Deliberately-accepted gaps (e.g. the TD-54/TD-49 hold on cascading the
post-TD-47 dnscheck volume into intelligence.protocol_signal_regimes) live
in staleness_allowlist.json next to this script, each entry carrying a TD
reference, a one-line reason and the last day it holds. Allowlisted
violations are reported but do not fail the check; only NEW, undocumented
staleness exits non-zero.

ALLOWLIST ENTRIES (TD-194, 2027-01-02)
--------------------------------------
    a stale edge:     {"downstream": "marts.a", "upstream": "int.b",
                       "td_ref": "TD-0", "reason": "...", "until": "2027-03-31"}
    a missing table:  {"missing_table": "marts.a",
                       "td_ref": "TD-0", "reason": "...", "until": "2027-03-31"}
`until` is the last day (UTC) on which the entry holds. After that day the
entry excuses nothing and is itself a violation until it is removed or
renewed.

MECHANISM NOTES (verified 2026-07-05, see ADR-0005)
---------------------------------------------------
- The dependency graph comes from `bruin internal parse-pipeline`, which
  emits the whole pipeline as JSON in one call and works without .bruin.yml
  (parsing needs no connection config, so it runs in CI from a bare
  checkout). It is an *internal* bruin command, so its output shape is
  validated defensively below and the script exits 2 with a clear message
  if a bruin upgrade ever changes it.
- Build times come from each dataset's `__TABLES__` metatable
  (`creation_time`, epoch millis). Two seemingly-nicer alternatives
  were checked and do NOT work here: INFORMATION_SCHEMA.TABLES has no
  last-modified column at all, and the region-wide
  INFORMATION_SCHEMA.TABLE_STORAGE view is access-denied for this
  project's accounts.
- Why creation_time, not last_modified_time (TD-174, 2026-12-03): a
  metadata-only update -- `bruin run --only push-metadata`, the
  pipeline's `metadata_push` setting, or safe_materialize.py's TD-165
  expiry clearing -- bumps last_modified_time without changing any data.
  On an upstream that produced false violations (the 2026-12-03 failure,
  11 edges, after column descriptions were pushed on 2026-12-02); on a
  downstream it could hide a real one. A `create+replace` rebuild is a
  CREATE TABLE AS SELECT that resets creation_time, and a metadata update
  does not touch it, so creation_time is the time the data was built.
  VALIDITY CONDITION: this holds only because every monitored asset uses
  `strategy: create+replace` (41 of 41 on 2026-12-03). An incremental,
  merge or append asset keeps its original creation_time across data
  writes and would silently look older than it is; revisit this signal
  before adding one.
- Only assets with type=bq.sql and materialization.type=table are
  monitored. Seeds (type=bq.seed) count as sources (TD-194): a table built
  before the last load of its seed is stale, and a seed without a table is
  a missing table. Python assets are skipped because their declared names do not
  reliably map to BigQuery tables (e.g. load.ooni_to_gcs writes to GCS;
  the raw.* assets' declared dataset does not exist -- see TD-42), views
  are skipped because they read live and cannot be data-stale, and
  check-only assets (no materialization) produce no table to compare.
- No tolerance window is applied. Within a single `bruin run`, upstreams
  finish before downstreams start, so timestamps are correctly ordered;
  any inversion means the downstream genuinely was not rebuilt after its
  upstream changed. Caveat: rerunning an upstream with byte-identical
  output still bumps its timestamp and will flag downstreams -- that is
  accepted (the check cannot cheaply prove output equality; rematerialize
  the downstream or allowlist with a TD reference). Within one run each
  table's creation_time falls inside its own CTAS job, so a downstream
  created after its upstream's job finished is correctly ordered.

EXIT CODES
----------
    0  no violations, or every violation is allowlisted
    1  at least one NEW (non-allowlisted) stale edge, or an allowlist entry
       past its date
    2  operational error (bruin parse failed/changed shape, BigQuery
       unreachable, malformed allowlist), or not a single edge was checked
    3  a monitored table or a seed doesn't exist, and no allowlist entry
       names it
If several apply: 2, then 3, then 1. Each one found is logged.
safe_materialize.py turns this 3 into its own 6.

USAGE
-----
    python Bruin/scripts/staleness_check/check_materialization_staleness.py \\
        [--project-id encoded-joy-485413-k5] \\
        [--pipeline-dir Bruin] \\
        [--allowlist Bruin/scripts/staleness_check/staleness_allowlist.json]

Defaults resolve relative to this file's location and the
GOOGLE_CLOUD_PROJECT / GCP_PROJECT_ID environment variables, so a bare
invocation works both in the Codespace and in CI.
"""

import argparse
import json
import logging
import os
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from google.cloud import bigquery

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger("staleness_check")

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_PIPELINE_DIR = SCRIPT_DIR.parents[1]  # Bruin/
DEFAULT_ALLOWLIST = SCRIPT_DIR / "staleness_allowlist.json"

EXIT_OK = 0
EXIT_NEW_VIOLATIONS = 1
EXIT_OPERATIONAL = 2
EXIT_MISSING_TABLE = 3


def parse_pipeline(pipeline_dir: Path) -> list[dict]:
    """Run `bruin internal parse-pipeline` and return the asset list.

    Validates the output shape defensively: this is an internal bruin
    command, so a CLI upgrade could change it without notice. Any shape
    surprise is an operational error (exit 2), never a silent pass.
    """
    try:
        proc = subprocess.run(
            ["bruin", "internal", "parse-pipeline", str(pipeline_dir)],
            capture_output=True,
            text=True,
            check=True,
        )
    except FileNotFoundError:
        log.error("bruin CLI not found on PATH")
        sys.exit(EXIT_OPERATIONAL)
    except subprocess.CalledProcessError as exc:
        log.error("bruin internal parse-pipeline failed: %s", exc.stderr.strip())
        sys.exit(EXIT_OPERATIONAL)

    try:
        pipeline = json.loads(proc.stdout)
        assets = pipeline["assets"]
        assert isinstance(assets, list) and assets
        for a in assets:
            assert "name" in a and "type" in a
    except (json.JSONDecodeError, KeyError, AssertionError) as exc:
        log.error(
            "bruin internal parse-pipeline output did not match the expected "
            "shape (assets[].name/type/upstreams). The bruin CLI may have "
            "changed its internal output format -- see ADR-0005 mechanism "
            "notes. Parse error: %r",
            exc,
        )
        sys.exit(EXIT_OPERATIONAL)

    return assets


def monitored_assets(assets: list[dict]) -> tuple[dict[str, dict], list[tuple[str, str]]]:
    """Split assets into monitored (bq.sql table materializations) and
    skipped (everything whose declared name cannot be trusted to map to a
    comparable BigQuery table -- python assets, views, check-only assets)."""
    monitored: dict[str, dict] = {}
    skipped: list[tuple[str, str]] = []
    for a in assets:
        mat = (a.get("materialization") or {}).get("type") or ""
        if a["type"] == "bq.sql" and mat == "table":
            monitored[a["name"]] = a
        else:
            reason = f"type={a['type']}, materialization={mat or 'none'}"
            skipped.append((a["name"], reason))
    return monitored, skipped


def fetch_build_times(client: bigquery.Client, project_id: str,
                      datasets: list[str]) -> dict[str, int]:
    """Return {dataset.table: creation_epoch_millis} for every table in the
    given datasets, via each dataset's __TABLES__ metatable.

    creation_time, not last_modified_time: see the TD-174 note in the module
    docstring. A metadata-only update bumps last_modified_time without a
    rebuild; a create+replace rebuild resets creation_time."""
    union = "\nUNION ALL\n".join(
        f"SELECT '{ds}' AS ds, table_id, creation_time "
        f"FROM `{project_id}.{ds}.__TABLES__`"
        for ds in datasets
    )
    try:
        rows = client.query(union).result()
    except Exception as exc:  # operational, not a staleness finding
        log.error("BigQuery __TABLES__ metadata query failed: %s", exc)
        sys.exit(EXIT_OPERATIONAL)
    return {f"{r.ds}.{r.table_id}": int(r.creation_time) for r in rows}


def load_allowlist(path: Path, today: date) -> tuple[
        dict[tuple[str, str], dict], dict[str, dict], list[dict]]:
    """Return (stale edges, missing tables, expired entries). The first two
    hold only entries that are still in force.

    Every entry must carry a TD reference, a reason, a last day, and either
    downstream and upstream or missing_table -- an entry without provenance
    is malformed."""
    edges: dict[tuple[str, str], dict] = {}
    missing: dict[str, dict] = {}
    expired: list[dict] = []
    if not path.exists():
        log.warning("allowlist file not found at %s -- treating as empty", path)
        return edges, missing, expired
    try:
        entries = json.loads(path.read_text())
        assert isinstance(entries, list)
        for e in entries:
            assert isinstance(e, dict), f"allowlist entry isn't an object: {e}"
            names = ("missing_table",) if "missing_table" in e else ("downstream", "upstream")
            assert set(e) == {*names, "td_ref", "reason", "until"} and all(e.values()), (
                f"allowlist entry must have exactly {', '.join(names)}, td_ref, "
                f"reason and until, none of them empty: {e}")
            if date.fromisoformat(e["until"]) < today:
                expired.append(e)
            elif "missing_table" in e:
                missing[e["missing_table"]] = e
            else:
                edges[(e["downstream"], e["upstream"])] = e
        return edges, missing, expired
    except (json.JSONDecodeError, AssertionError, TypeError, ValueError) as exc:
        log.error("malformed allowlist %s: %s", path, exc)
        sys.exit(EXIT_OPERATIONAL)


def fmt_ts(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime(
        "%Y-%m-%d %H:%M UTC")


def evaluate_edges(
    monitored: dict[str, dict],
    build_times: dict[str, int],
    allowlist: dict[tuple[str, str], dict],
    seeds: frozenset[str] = frozenset(),
) -> tuple[int, int, list[str], set[tuple[str, str]]]:
    """Compare build times across every edge from a monitored table or a seed
    to a monitored table.

    Returns (checked_edges, skipped_edges, new_violations, allowlisted_hits).
    """
    checked_edges = 0
    skipped_edges = 0
    new_violations: list[str] = []
    allowlisted_hits: set[tuple[str, str]] = set()

    for name, asset in sorted(monitored.items()):
        for up in asset.get("upstreams") or []:
            if up.get("type") != "asset":
                skipped_edges += 1
                continue
            up_name = up.get("value")
            if ((up_name not in monitored and up_name not in seeds)
                    or name not in build_times
                    or up_name not in build_times):
                skipped_edges += 1
                continue
            checked_edges += 1
            ts_down, ts_up = build_times[name], build_times[up_name]
            if ts_up <= ts_down:
                continue
            days = (ts_up - ts_down) / 86_400_000
            detail = (
                f"{name} (built {fmt_ts(ts_down)}) is stale relative to "
                f"{up_name} (rebuilt {fmt_ts(ts_up)}, {days:.1f} days newer)"
            )
            entry = allowlist.get((name, up_name))
            if entry:
                allowlisted_hits.add((name, up_name))
                log.info("ALLOWLISTED [%s] %s -- %s",
                         entry["td_ref"], detail, entry["reason"])
            else:
                new_violations.append(detail)
                log.error("NEW STALENESS: %s", detail)

    return checked_edges, skipped_edges, new_violations, allowlisted_hits


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[2])
    parser.add_argument(
        "--project-id",
        default=os.environ.get("GOOGLE_CLOUD_PROJECT")
        or os.environ.get("GCP_PROJECT_ID"),
        help="GCP project id (default: GOOGLE_CLOUD_PROJECT / GCP_PROJECT_ID env)",
    )
    parser.add_argument("--pipeline-dir", type=Path, default=DEFAULT_PIPELINE_DIR)
    parser.add_argument("--allowlist", type=Path, default=DEFAULT_ALLOWLIST)
    args = parser.parse_args()

    if not args.project_id:
        log.error("no project id: pass --project-id or set GOOGLE_CLOUD_PROJECT")
        return EXIT_OPERATIONAL

    assets = parse_pipeline(args.pipeline_dir)
    monitored, skipped = monitored_assets(assets)
    seeds = frozenset(a["name"] for a in assets if a["type"] == "bq.seed")
    allowlist, allowed_missing, expired = load_allowlist(
        args.allowlist, datetime.now(timezone.utc).date())

    log.info(
        "parsed %d assets: %d monitored (bq.sql table), %d seed(s) as sources, "
        "%d skipped",
        len(assets), len(monitored), len(seeds), len(skipped) - len(seeds),
    )
    for name, reason in skipped:
        log.debug("skipped %s (%s)", name, reason)

    datasets = sorted({n.split(".")[0] for n in [*monitored, *seeds]})
    client = bigquery.Client(project=args.project_id)
    build_times = fetch_build_times(client, args.project_id, datasets)

    # A table that doesn't exist fails the check (TD-194): its edges can't be
    # evaluated, so a PASS would say nothing about it. An asset that is
    # legitimately not built yet needs a missing_table allowlist entry.
    absent = sorted(n for n in [*monitored, *seeds] if n not in build_times)
    missing = [n for n in absent if n not in allowed_missing]
    for name in absent:
        entry = allowed_missing.get(name)
        if entry:
            log.info("ALLOWLISTED [%s] no live table: %s -- %s",
                     entry["td_ref"], name, entry["reason"])
        else:
            log.error("MISSING TABLE: %s", name)
    for name, entry in allowed_missing.items():
        if name not in absent:
            log.warning("allowlist entry no longer needed, the table exists "
                        "(prune it): %s [%s]", name, entry["td_ref"])
    for entry in expired:
        log.error("ALLOWLIST ENTRY PAST ITS DATE: %s", entry)

    checked_edges, skipped_edges, new_violations, allowlisted_hits = (
        evaluate_edges(monitored, build_times, allowlist, seeds))

    # Allowlist hygiene: entries that no longer match any live violation
    # should be pruned once their TD item resolves, not accumulate forever.
    for key, entry in allowlist.items():
        if key not in allowlisted_hits:
            log.warning(
                "allowlist entry no longer matches a live violation "
                "(resolved? prune it): %s <- %s [%s]",
                key[0], key[1], entry["td_ref"],
            )

    log.info(
        "checked %d table-to-table edges (%d skipped: non-table endpoint), "
        "%d allowlisted violation(s), %d NEW violation(s), %d missing table(s)",
        checked_edges, skipped_edges, len(allowlisted_hits),
        len(new_violations), len(missing),
    )

    if expired:
        log.error(
            "FAIL: %d allowlist entr(ies) past their date. Fix the gap and "
            "remove the entry, or renew it with a new date, in %s.",
            len(expired), args.allowlist,
        )
    if new_violations:
        log.error(
            "FAIL: %d new stale edge(s). Either rematerialize the stale "
            "asset(s) downstream-of-change, or -- if the gap is deliberate -- "
            "add an allowlist entry with a TD reference and reason in %s.",
            len(new_violations), args.allowlist,
        )
    if missing:
        log.error(
            "FAIL: %d table(s) don't exist. Rebuild them, or -- if that is "
            "deliberate -- add a missing_table allowlist entry in %s.",
            len(missing), args.allowlist,
        )
    if not checked_edges:
        log.error("FAIL: not a single edge was checked, so this run says "
                  "nothing about staleness.")
        return EXIT_OPERATIONAL
    if missing:
        return EXIT_MISSING_TABLE
    if new_violations or expired:
        return EXIT_NEW_VIOLATIONS

    log.info("PASS: no undocumented staleness.")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
