#!/usr/bin/env python3
"""
private_ooni.py
===============
Builds CLIO's OONI tables in a private dataset, from files that aren't released
yet, and says in counts whether a rebuild of the live tables would stop.
Runbook: docs/03-development/adding-newer-ooni-data.md.

    look <file.parquet>            what is in a new file, before anything is loaded
    create --dataset <name>        make the private dataset
    build --dataset <name> --dry-run            the price of each step
    build --dataset <name> --max-gib <number>   the build

It prints counts only: rows by test, version and month, and the rows that each
check in the assets' headers stops. Never a verdict, a failure, a result_state or a
row. Every answer from BigQuery goes through counts(), which refuses an answer with
any other column than the ones asked for. An error is shown by its type and job ID,
because BigQuery's own message can quote a value.

THE TABLES
The SQL of each asset is used as it is. Only the variables are filled in, and the
names of the OONI tables are pointed to the private dataset (stg.ooni_x becomes
<dataset>.stg_ooni_x). Which tables: everything that is built from
stg.ooni_measurements and is needed for int.ooni_measurement_verdicts or
int.ooni_experiment_results, by the assets' own depends. Any other table or function
they name is read from the live datasets, and has to be in depends too.

--own-copy <asset> builds a reference table from the repository instead, so that new
rows of the receive-time lookup or a new test version can be tried here first.

The period is that of the files attached to <dataset>.ooni_measurements by
Bruin/assets/load/ooni_to_gcs.py --target private, as the list of files has it.

THE DATASET
It is refused if its name is used in the pipeline, if its access list holds anyone
but the project's owners, or if everyone, bruin-ci or the dashboard's account holds a
role on the whole project that could read data.

THE PRICE
The plan dry-runs each step on the live tables and scales the result by the size of
the files. The base table reads files in the bucket, which a dry run can't price, so
its figure is the measured one in scripts/ooni_file_list.py, scaled the same way. During the
build each step is dry-run again on its real input, and BigQuery gets what is left of
the cap as its own limit.

Exit codes: 0 done; 1 stopped by a rule, or the look found something to review;
2 something failed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from functools import cache
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[3]
ASSETS = REPO / "Bruin/assets"
PIPELINE = REPO / "Bruin/pipeline.yml"
sys.path.insert(0, str(REPO / "scripts"))

from ooni_file_list import (  # noqa: E402
    BASE_TABLE_GIB,
    FileListError,
    growth,
    read_file_list,
    released_files,
)

BASE = "stg.ooni_measurements"
ENDS = ("int.ooni_measurement_verdicts", "int.ooni_experiment_results")
EXTERNAL = "ooni_measurements"  # the load step's table, in every dataset
VERSIONS = "marts.dim_ooni_probe_version_accuracy"
LOCATION = "us-central1"

# Who must not read the dataset through a role on the whole project.
OUTSIDERS = re.compile(
    r"allUsers|allAuthenticatedUsers|serviceAccount:(bruin-ci|clio-streamlit-dashboard)@.*")
HARMLESS_ROLES = {"roles/bigquery.jobUser"}  # may run a query, may read nothing
OWNERS_ONLY = [("OWNER", "specialGroup", "projectOwners")]

GIB = 1024 ** 3
MIN_BILLED = 10 * 1024 ** 2  # BigQuery's minimum for each table in a query


class Stop(RuntimeError):
    """A rule stopped the run. The text is ours, so it never quotes the data."""


# ---------------------------------------------------------------------------
# COUNTS ONLY
# ---------------------------------------------------------------------------
# Text that may be shown, by column. Anything else in these columns is hidden too: a
# probe decides what its test name and version say.
SHOWN_TEXT = {
    "test_name": re.compile(r"[a-z][a-z0-9_]{0,39}"),
    "test_version": re.compile(r"\d{1,4}(\.\d{1,4}){1,3}(-(alpha|beta|rc)(\.\d{1,4})?)?"),
    "month": re.compile(r"\d{4}-\d{2}"),
}
HIDDEN = "(not shown)"


def counts(rows: Iterable[Any], *columns: str) -> list[tuple[Any, ...]]:
    """The rows of an answer as tuples: the named text columns, then one count, n.

    The only way from an answer to the screen. An answer with another column, or with
    something else than a count in n, stops the run without being shown.
    """
    shown: Counter[tuple[str, ...]] = Counter()
    for row in rows:
        if sorted(row.keys()) != sorted((*columns, "n")):
            raise Stop("An answer had other columns than the counts asked for. Not shown.")
        n = row["n"]
        if not isinstance(n, int) or isinstance(n, bool) or n < 0:
            raise Stop("An answer had something else than a count. Not shown.")
        key = tuple(
            row[column] if isinstance(row[column], str)
            and SHOWN_TEXT[column].fullmatch(row[column]) else HIDDEN
            for column in columns)
        shown[key] += n
    return [(*key, n) for key, n in sorted(shown.items())]


# ---------------------------------------------------------------------------
# THE ASSETS
# ---------------------------------------------------------------------------
@dataclass
class Asset:
    name: str
    path: Path
    header: dict[str, Any]
    sql: str = ""
    depends: list[str] = field(default_factory=list)

    @property
    def builds_a_table(self) -> bool:
        return (self.header.get("materialization") or {}).get("type") == "table"


SQL_HEADER = re.compile(r"/\*\s*@bruin(.*?)@bruin\s*\*/", re.S)


@cache
def read_assets() -> dict[str, Asset]:
    assets = {}
    for path in sorted([*ASSETS.rglob("*.sql"), *ASSETS.rglob("*.asset.yml")]):
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".sql":
            found = SQL_HEADER.search(text)
            if not found:
                raise Stop(f"{path.name} has no @bruin header")
            header, sql = yaml.safe_load(found.group(1)), text[found.end():]
        else:
            header, sql = yaml.safe_load(text), ""
        depends = [item if isinstance(item, str) else item["asset"]
                   for item in header.get("depends") or []]
        assets[header["name"]] = Asset(header["name"], path, header, sql, depends)
    return assets


def _upstream(assets: dict[str, Asset], name: str, seen: set[str]) -> set[str]:
    for above in assets[name].depends if name in assets else []:
        if above not in seen:
            seen.add(above)
            _upstream(assets, above, seen)
    return seen


def build_order(assets: dict[str, Asset], own_copies: Iterable[str] = ()) -> list[str]:
    """The tables to build, each after the ones it reads."""
    needed = set(ENDS).union(*(_upstream(assets, end, set()) for end in ENDS))
    built = {name for name in needed
             if name == BASE or BASE in _upstream(assets, name, set())}
    references = {above for name in built for above in assets[name].depends
                  if above in assets} - built
    for name in own_copies:
        if name not in references:
            raise Stop(f"{name} isn't a reference table of this build. They are: "
                       f"{', '.join(sorted(references))}")
        built.add(name)
    order: list[str] = []
    while len(order) < len(built):
        ready = sorted(name for name in built - set(order)
                       if not set(assets[name].depends) & built - set(order))
        if not ready:
            raise Stop("The assets depend on each other in a circle")
        order.extend(ready)
    return order


def variables() -> dict[str, str]:
    declared = yaml.safe_load(PIPELINE.read_text(encoding="utf-8"))["variables"]
    return {name: str(item["default"]) for name, item in declared.items()}


def fill_in(sql: str, values: dict[str, str]) -> str:
    def value(found: re.Match) -> str:
        if found.group(1) not in values:
            raise Stop(f"The pipeline has no variable {found.group(1)}")
        return values[found.group(1)]

    filled = re.sub(r"\{\{\s*var\.(\w+)\s*\}\}", value, sql)
    if "{{" in filled or "{%" in filled:
        raise Stop("An asset uses a template this script can't fill in")
    return filled


def private_name(name: str) -> str:
    return name.replace(".", "_")


def point_to(sql: str, asset: Asset, values: dict[str, str], dataset: str,
             private: set[str]) -> str:
    """Fill in the variables and point the private tables to the dataset."""
    sql = fill_in(sql, values)
    project = values["project_id"]
    datasets = sorted({name.split(".")[0] for name in read_assets()} | {values["bq_dataset"]})
    known = {*asset.depends, asset.name}

    def target(found: re.Match) -> str:
        name = f"{found.group(1)}.{found.group(2)}"
        if name in private:
            return f"`{project}.{dataset}.{private_name(name)}`"
        if name == f"{values['bq_dataset']}.{EXTERNAL}":
            return f"`{project}.{dataset}.{EXTERNAL}`"
        if name in known or f"{found.group(1)}.udf_{found.group(2)}" in known:
            return found.group(0)
        raise Stop(f"{asset.name} reads {name}, which isn't in its depends")

    pointed = re.sub(rf"`{re.escape(project)}\.(\w+)\.(\w+)`", target, sql)
    # Nothing may be left that names a table in another way.
    rest = re.sub(r"`[^`\n]*`|'[^'\n]*'|\"[^\"\n]*\"|--[^\n]*|/\*.*?\*/", "", pointed, flags=re.S)
    if re.search(rf"\b({'|'.join(datasets)})\.\w", rest):
        raise Stop(f"{asset.name} names a table without backticks or without the project")
    return pointed


# ---------------------------------------------------------------------------
# THE CHECKS IN THE HEADERS
# ---------------------------------------------------------------------------
def check_queries(asset: Asset) -> dict[str, str]:
    """A query for each check, giving the rows it stops as n. Not filled in yet."""
    table = f"`{{{{ var.project_id }}}}.{asset.name}`"
    found = {}
    for column in asset.header.get("columns") or []:
        name = column["name"]
        for check in column.get("checks") or []:
            kind = check["name"]
            if kind == "not_null":
                count = f"COUNTIF({name} IS NULL)"
            elif kind == "unique":
                count = f"COUNT({name}) - COUNT(DISTINCT {name})"
            elif kind == "accepted_values":
                allowed = ", ".join(f"'{value}'" for value in check["value"])
                count = f"COUNTIF(CAST({name} AS STRING) NOT IN ({allowed}))"
            else:
                raise Stop(f"{asset.name}: this script can't count what the check {kind} stops")
            found[f"{name}: {kind}"] = f"SELECT {count} AS n FROM {table}"
    for check in asset.header.get("custom_checks") or []:
        if check.get("value") != 0:
            raise Stop(f"{asset.name}: {check['name']} doesn't expect 0, so its answer "
                       "isn't a number of rows")
        query = check["query"].strip().rstrip(";")
        found[check["name"]] = f"SELECT (\n{query}\n) AS n"
    return found


# ---------------------------------------------------------------------------
# THE PRIVATE DATASET
# ---------------------------------------------------------------------------
def project_roles(project: str) -> list[dict[str, Any]]:
    """Who holds which role on the whole project."""
    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    credentials, _ = google.auth.default(
        scopes=["https://www.googleapis.com/auth/cloud-platform"])
    answer = AuthorizedSession(credentials).post(
        f"https://cloudresourcemanager.googleapis.com/v1/projects/{project}:getIamPolicy",
        json={}, timeout=60)
    if answer.status_code != 200:
        raise Stop("The roles on the project can't be read, so nothing shows who could read "
                   f"the dataset (status {answer.status_code})")
    return answer.json().get("bindings", [])


def check_name(dataset: str) -> None:
    if not re.fullmatch(r"[A-Za-z]\w{2,99}", dataset, re.ASCII):
        raise Stop("The dataset's name isn't a plain name")
    values = variables()
    used = {name.split(".")[0] for name in read_assets()} | {values["bq_dataset"]}
    for path in sorted(ASSETS.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        used |= set(re.findall(r"^name:\s*(\w+)\.", text, re.M))
        used |= set(re.findall(r"^DATASET = \"(\w+)\"", text, re.M))
    others = {"civil_liberties_prod", "outage_records_private", "llm_derived", "audit"}
    if dataset.lower() in {name.lower() for name in used | others}:
        raise Stop(f"{dataset} is used by something else. The private build needs a dataset "
                   "of its own")


def check_private_dataset(client: Any, dataset: str) -> None:
    """Raise unless the dataset is its own and only the project's owners can read it."""
    from google.api_core.exceptions import NotFound

    check_name(dataset)
    try:
        found = client.get_dataset(f"{client.project}.{dataset}")
    except NotFound:
        raise Stop(f"{dataset} doesn't exist. Make it with: private_ooni.py create "
                   f"--dataset {dataset}") from None
    access = sorted((entry.role or "", entry.entity_type or "", str(entry.entity_id))
                    for entry in found.access_entries)
    if access != OWNERS_ONLY:
        raise Stop(f"{dataset} can be read by more than the project's owners. Correct its "
                   "access list first")
    for binding in project_roles(client.project):
        if binding.get("role") in HARMLESS_ROLES:
            continue
        if any(OUTSIDERS.fullmatch(member) for member in binding.get("members") or []):
            raise Stop(f"{binding.get('role')} on the whole project lets everyone, bruin-ci or "
                       f"the dashboard's account read {dataset}")


def create_dataset(client: Any, dataset: str) -> None:
    from google.cloud import bigquery

    check_name(dataset)
    new = bigquery.Dataset(f"{client.project}.{dataset}")
    new.location = LOCATION
    new.description = "Private: OONI tables built from files that aren't released yet."
    new.access_entries = [bigquery.AccessEntry(role=role, entity_type=kind, entity_id=who)
                          for role, kind, who in OWNERS_ONLY]
    client.create_dataset(new)
    check_private_dataset(client, dataset)  # read back what BigQuery stored


# ---------------------------------------------------------------------------
# THE BUILD
# ---------------------------------------------------------------------------
@dataclass
class Step:
    label: str
    private_sql: str
    live_sql: str
    asset: Asset
    kind: str  # "table", "guard", "seed", "rows" or "check"


def attached_files(client: Any, dataset: str) -> list[dict[str, Any]]:
    """The listed files behind the private dataset's external table."""
    from google.api_core.exceptions import NotFound

    try:
        config = client.get_table(
            f"{client.project}.{dataset}.{EXTERNAL}").external_data_configuration
    except NotFound:
        config = None
    if not config:
        raise Stop(f"{dataset}.{EXTERNAL} isn't there. Load files first: "
                   "Bruin/assets/load/ooni_to_gcs.py --target private")
    listed = {entry["object"]: entry for entry in read_file_list()}
    objects = [uri.removeprefix("gs://").partition("/")[2] for uri in config.source_uris]
    if set(objects) - set(listed):
        raise Stop(f"{dataset}.{EXTERNAL} reads a file that isn't in the list of files")
    return sorted((listed[name] for name in objects), key=lambda entry: entry["first_day"])


def plan(dataset: str, files: list[dict[str, Any]], own_copies: Iterable[str]) -> list[Step]:
    assets = read_assets()
    order = build_order(assets, own_copies)
    private = set(order)
    values = {**variables(), "start_date": str(files[0]["first_day"]),
              "end_date": str(files[-1]["last_day"])}

    def step(label: str, sql: str, asset: Asset, kind: str) -> Step:
        return Step(label, point_to(sql, asset, values, dataset, private),
                    fill_in(sql, values), asset, kind)

    steps = []
    for name in order:
        asset = assets[name]
        if not asset.sql:
            steps.append(Step(f"load {name}", "", "", asset, "seed"))
        else:
            steps.append(step(("build " if asset.builds_a_table else "run ") + name, asset.sql,
                              asset, "table" if asset.builds_a_table else "guard"))
    steps.append(step(
        "count rows by test, version and month",
        "SELECT test_name, test_version, FORMAT_DATE('%Y-%m', measurement_date) AS month, "
        f"COUNT(*) AS n FROM `{{{{ var.project_id }}}}.{BASE}` GROUP BY 1, 2, 3",
        assets[BASE], "rows"))
    for name in order:
        # A check may name a table that its asset's depends doesn't.
        asset = assets[name]
        reader = Asset(name, asset.path, asset.header, "", [*asset.depends, *order])
        steps += [step(f"check {name}: {check}", sql, reader, "check")
                  for check, sql in check_queries(asset).items()]
    return steps


def dry_run(client: Any, sql: str) -> int:
    from google.cloud import bigquery

    job = client.query(sql, job_config=bigquery.QueryJobConfig(
        dry_run=True, use_query_cache=False))
    tables = len(job.referenced_tables or [])
    return max(int(job.total_bytes_processed), MIN_BILLED * tables)


def estimate(client: Any, step: Step, files: list[dict[str, Any]], scale: float) -> float:
    """Bytes. scale is the size of these files against the live ones."""
    if step.kind == "seed":
        return 0.0
    if step.asset.name == BASE and step.kind == "table":
        return max(BASE_TABLE_GIB * GIB * growth(files), MIN_BILLED)
    return max(dry_run(client, step.live_sql) * scale, MIN_BILLED)


def print_plan(steps: list[Step], prices: list[float]) -> None:
    for step, price in zip(steps, prices):
        print(f"  {price / GIB:9.3f} GiB  {step.label}")
    print(f"  {sum(prices) / GIB:9.3f} GiB  in all, estimated")


def seed_schema(asset: Asset) -> list[Any]:
    from google.cloud import bigquery

    return [bigquery.SchemaField(column["name"], column["type"].upper())
            for column in asset.header["columns"]]


class Build:
    def __init__(self, client: Any, dataset: str, cap: float):
        self.client, self.dataset, self.cap = client, dataset, cap
        self.billed = 0
        self.failures = 0

    def _query(self, step: Step) -> Any:
        from google.cloud import bigquery

        # The base table reads files, which a dry run can't price. BigQuery's own limit
        # below still holds for it.
        if not (step.asset.name == BASE and step.kind == "table"):
            price = dry_run(self.client, step.private_sql)
            if self.billed + price > self.cap:
                raise Stop(f"{step.label} would cost {price / GIB:.3f} GiB, which is over what is "
                           f"left of the cap ({(self.cap - self.billed) / GIB:.3f} GiB)")
        config = bigquery.QueryJobConfig(
            use_query_cache=False,
            maximum_bytes_billed=int(self.cap - self.billed))
        if step.kind == "table":
            layout = step.asset.header["materialization"]
            config.destination = (
                f"{self.client.project}.{self.dataset}.{private_name(step.asset.name)}")
            config.write_disposition = "WRITE_TRUNCATE"
            if layout.get("partition_by"):
                config.time_partitioning = bigquery.TimePartitioning(field=layout["partition_by"])
            config.clustering_fields = layout.get("cluster_by")
        job = self.client.query(step.private_sql, job_config=config)
        try:
            answer = job.result()
        except Exception as exc:
            # Not the message, and no chained error: BigQuery can quote a value in it.
            raise Stop(f"{step.label} failed: {type(exc).__name__}, job {job.job_id}") from None
        self.billed += int(job.total_bytes_billed or 0)
        return answer

    def _load_seed(self, step: Step) -> None:
        from google.cloud import bigquery

        path = step.asset.path.parent / step.asset.header["parameters"]["path"]
        with open(path, "rb") as handle:
            job = self.client.load_table_from_file(
                handle, f"{self.client.project}.{self.dataset}.{private_name(step.asset.name)}",
                job_config=bigquery.LoadJobConfig(
                    source_format="CSV", skip_leading_rows=1, write_disposition="WRITE_TRUNCATE",
                    schema=seed_schema(step.asset)))
        try:
            job.result()
        except Exception as exc:
            raise Stop(f"{step.label} failed: {type(exc).__name__}, job {job.job_id}") from None

    def run(self, steps: list[Step]) -> None:
        for step in steps:
            if step.kind == "seed":
                self._load_seed(step)
                print(f"done: {step.label}")
                continue
            answer = self._query(step)
            if step.kind == "rows":
                print("rows by test, version and month:")
                for test, version, month, n in counts(answer, "test_name", "test_version", "month"):
                    print(f"  {test:<20} {version:<12} {month}  {n:>9,}")
                print("rows that each check stops:")
            elif step.kind == "check":
                found = counts(answer)
                if len(found) != 1:
                    raise Stop(f"{step.label} gave no count")
                n = found[0][0]
                self.failures += n > 0
                print(f"  {n:>9,}  {step.label.removeprefix('check ')}")
            else:
                print(f"done: {step.label}")


def build(client: Any, dataset: str, own_copies: list[str], is_dry_run: bool,
          max_gib: float | None) -> int:
    check_private_dataset(client, dataset)
    files = attached_files(client, dataset)
    steps = plan(dataset, files, own_copies)
    scale = growth(files) / growth(released_files(read_file_list()))
    print(f"{client.project}.{dataset}: {len(files)} file(s), {files[0]['first_day']} to "
          f"{files[-1]['last_day']}")
    prices = [estimate(client, step, files, scale) for step in steps]
    print_plan(steps, prices)
    if is_dry_run:
        print("dry run: nothing was built")
        return 0
    if max_gib is None:
        raise Stop("Give the cap with --max-gib. Nothing was built")
    if sum(prices) > max_gib * GIB:
        raise Stop(f"The estimate is over the cap of {max_gib} GiB. Nothing was built")
    job = Build(client, dataset, max_gib * GIB)
    try:
        job.run(steps)
    finally:
        print(f"billed: {job.billed / GIB:.3f} GiB")
    print(f"checks that would stop a rebuild: {job.failures}")
    return 1 if job.failures else 0


# ---------------------------------------------------------------------------
# A LOOK AT A NEW FILE
# ---------------------------------------------------------------------------
def known_versions() -> set[tuple[str, str]]:
    """The test versions in the version table, from its own SQL."""
    sql = re.sub(r"--[^\n]*", "", read_assets()[VERSIONS].sql)
    found = re.findall(
        r"STRUCT\(\s*'([^']+)'(?: AS test_name)?,\s*'([^']+)'(?: AS test_version)?,", sql)
    if not found or len(found) != len(re.findall(r"\bSTRUCT\(", sql)):
        raise Stop(f"The versions in {VERSIONS} can't be read")
    return set(found)


def months(first: date, last: date) -> list[str]:
    return [f"{index // 12}-{index % 12 + 1:02d}"
            for index in range(first.year * 12 + first.month - 1, last.year * 12 + last.month)]


def look(parquet: Path) -> int:
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    from fetch_ooni_receive_times import LOOKUP, band_rows, read_lookup, still_needed

    manifest_file = parquet.with_suffix(".manifest.json")
    for path in (parquet, manifest_file):
        if not path.exists():
            raise Stop(f"{path} doesn't exist")
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    period = months(date.fromisoformat(manifest["start_date"]),
                    date.fromisoformat(manifest["end_date"]))
    known = known_versions()
    tests = {test for test, _ in known}

    found: Counter[tuple[str | None, str | None, str]] = Counter()
    columns = ["test_name", "test_version", "measurement_date"]
    with pq.ParquetFile(parquet) as file:
        for batch in file.iter_batches(columns=columns):
            found.update(zip(
                batch.column("test_name").to_pylist(), batch.column("test_version").to_pylist(),
                pc.strftime(batch.column("measurement_date"), format="%Y-%m").to_pylist()))

    def show(title: str, rows: Iterable[tuple[Any, ...]], *names: str) -> int:
        lines = counts([dict(zip((*names, "n"), row)) for row in rows], *names)
        print(f"{title}: {len(lines):,}")
        for *words, n in lines:
            print(f"  {' '.join(words)}" + (f": {n:,} row(s)" if n else ""))
        return len(lines)

    print(f"rows: {found.total():,}, {manifest['start_date']} to {manifest['end_date']}")
    review = show("tests CLIO doesn't know",
                  ((test, n) for (test, _, _), n in found.items() if test not in tests),
                  "test_name")
    review += show("test versions CLIO doesn't know",
                   ((test, version, n) for (test, version, _), n in found.items()
                    if test in tests and (test, version) not in known),
                   "test_name", "test_version")
    present = {(test, month) for test, _, month in found}
    review += show("months without rows, for the tests CLIO knows",
                   ((test, month, 0) for test in sorted(tests) for month in period
                    if (test, month) not in present),
                   "test_name", "month")
    band, no_hour, no_report = band_rows(parquet)
    needed = still_needed(band, read_lookup(LOOKUP))
    missing = sum(band[key] for key in needed) + no_report
    print(f"rows that need the receive-time lookup and aren't in it: {missing:,}")
    print(f"rows without an archive hour: {no_hour:,}")
    return 1 if review or missing or no_hour else 0


# ---------------------------------------------------------------------------
# COMMAND LINE
# ---------------------------------------------------------------------------
def make_client(project: str) -> Any:
    from google.cloud import bigquery

    return bigquery.Client(project=project, location=LOCATION)


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build the OONI tables in a private dataset. Prints counts only.")
    commands = parser.add_subparsers(dest="command", required=True)
    looking = commands.add_parser("look", help="what is in a new Parquet file")
    looking.add_argument("parquet", type=Path)
    creating = commands.add_parser("create", help="make the private dataset")
    building = commands.add_parser("build", help="build the tables and run the checks")
    for command in (creating, building):
        command.add_argument("--dataset", required=True)
        command.add_argument("--project-id", default=os.environ.get("GOOGLE_CLOUD_PROJECT")
                             or variables()["project_id"])
    building.add_argument("--dry-run", action="store_true", help="show the price, build nothing")
    building.add_argument("--max-gib", type=float, help="the most the build may bill")
    building.add_argument("--own-copy", action="append", default=[], metavar="ASSET",
                          help="build this reference table from the repository; can be repeated")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.command == "look":
            return look(args.parquet)
        client = make_client(args.project_id)
        if args.command == "create":
            create_dataset(client, args.dataset)
            print(f"{args.dataset} is ready. Only the project's owners can read it.")
            return 0
        return build(client, args.dataset, args.own_copy, args.dry_run, args.max_gib)
    except (Stop, FileListError) as problem:
        print(f"STOPPED. {problem}", file=sys.stderr)
        return 1
    except Exception as error:  # never the text: it can quote a row
        print(f"FAILED: {type(error).__name__}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
