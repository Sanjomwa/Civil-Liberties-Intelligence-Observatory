"""@bruin
name: load.ooni_to_gcs
type: python
image: python:3.12
connection: duckdb-parquet

tags:
  - publish_cloud
  - dataset_ooni

description: |
  Points the BigQuery external table that the staging models read at every OONI
  file in Bruin/config/ooni_files.json, and uploads the ones that are new.
  A new Parquet has to agree with its manifest (SHA-256, size, rows) and with its
  entry in the list, and the manifest may list no bad files. Each version gets its
  own object name, so a file in use is never overwritten, and nothing is deleted.
  Before the switch every object has to be there with the listed size and MD5, and
  the periods may neither overlap nor leave a gap. After it, the table's rows are
  counted and compared with the sum in the list.
  The target is always named. A Bruin run loads the live table only
  (OONI_LOAD_TARGET=live) and refuses a file that isn't released. The private
  target is the command line of this file:
  docs/03-development/adding-newer-ooni-data.md.

depends:
  - raw.ooni_conflict_measurements

materialization:
  type: table
  strategy: create+replace
@bruin"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

import pandas as pd
import pyarrow.parquet as pq
from google.api_core.exceptions import NotFound
from google.cloud import bigquery, storage

# Repo root, computed from this file's location (TD-134/TD-153 pattern)
PROJECT_ROOT = Path(__file__).resolve().parents[3]

# Bruin puts the repo root on the path, not scripts/.
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

from ooni_file_list import check_periods, object_name, read_file_list  # noqa: E402

PROJECT_ID = os.getenv(
    "GOOGLE_CLOUD_PROJECT",
    "encoded-joy-485413-k5"
)
GCS_BUCKET = "civil-liberties-data"
LOCAL_DIR = PROJECT_ROOT / "data/dev/ooni"
DATASET = "civil_liberties_staging"
TABLE = "ooni_measurements"
TARGETS = ("live", "private")


def require_staging() -> str:
    """TARGET_ENV has to say staging. It is never guessed."""
    env = os.getenv("TARGET_ENV", "").strip().lower()
    if env == "prod":
        raise RuntimeError(
            "TARGET_ENV=prod is not supported here: the staging assets read "
            f"{DATASET} only, so nothing would read the loaded data. "
            "Use TARGET_ENV=staging.")
    if env != "staging":
        raise RuntimeError(
            f"TARGET_ENV has to be set to staging; it is {env or 'not set'!r}.")
    return env


def require_live() -> None:
    """A Bruin run goes on to rebuild the live tables, so it can only load those."""
    target = os.getenv("OONI_LOAD_TARGET", "").strip().lower()
    if target == "private":
        raise RuntimeError(
            "OONI_LOAD_TARGET=private can't be used in a Bruin run, which would go on to "
            "the live tables. Run this file from the command line: "
            "python Bruin/assets/load/ooni_to_gcs.py --target private ...")
    if target != "live":
        raise RuntimeError(
            f"OONI_LOAD_TARGET has to be set to live; it is {target or 'not set'!r}. "
            "It is never guessed.")


# ---------------------------------------------------------------------------
# A NEW LOCAL FILE
# ---------------------------------------------------------------------------
def file_digest(path: Path, algorithm: str) -> hashlib._Hash:
    with open(path, "rb") as handle:
        return hashlib.file_digest(handle, algorithm)


def file_md5(path: Path) -> str:
    """As the bucket writes it."""
    return base64.b64encode(file_digest(path, "md5").digest()).decode()


def manifest_of(parquet: Path) -> Path:
    return parquet.with_suffix(".manifest.json")


def read_manifest(manifest_file: Path) -> dict[str, Any]:
    try:
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise RuntimeError(f"{manifest_file} isn't readable JSON: {exc}") from exc
    needed = {"parquet_sha256", "parquet_bytes", "parquet_rows", "bad_files",
              "start_date", "end_date"}
    if missing := sorted(needed - set(manifest)):
        raise RuntimeError(f"{manifest_file} has no {', '.join(missing)}")
    return manifest


def check_local_file(parquet: Path, manifest_file: Path) -> dict[str, Any]:
    """Return the manifest if the Parquet file is the complete one it describes."""
    if not parquet.exists():
        raise FileNotFoundError(f"Missing local OONI Parquet: {parquet}")
    if not manifest_file.exists():
        raise FileNotFoundError(
            f"Missing manifest: {manifest_file}. Nothing shows that the Parquet file is "
            "complete; make both again with raw.ooni_conflict_measurements or "
            "scripts/local_ingest_ooni.py.")
    manifest = read_manifest(manifest_file)

    if manifest["bad_files"]:
        names = "\n".join(f"  {item['file']}: {item['reason']}"
                          for item in manifest["bad_files"])
        raise RuntimeError(
            f"The Parquet file was made without {len(manifest['bad_files'])} bad "
            f"file(s), so it isn't loaded:\n{names}")

    actual = {
        "parquet_bytes": parquet.stat().st_size,
        "parquet_sha256": file_digest(parquet, "sha256").hexdigest(),
    }
    # The row count is read only from a file whose bytes are the right ones.
    if all(actual[key] == manifest[key] for key in actual):
        actual["parquet_rows"] = pq.read_metadata(parquet).num_rows
    wrong = [f"  {key}: file {value}, manifest {manifest[key]}"
             for key, value in actual.items() if value != manifest[key]]
    if wrong:
        raise RuntimeError(
            "The Parquet file isn't the one its manifest describes:\n" + "\n".join(wrong))
    return manifest


def describe(parquet: Path) -> dict[str, Any]:
    """The list entry of a new local file. It starts as not released."""
    manifest = check_local_file(parquet, manifest_of(parquet))
    return {
        "first_day": manifest["start_date"],
        "last_day": manifest["end_date"],
        "object": object_name(manifest["parquet_sha256"]),
        "bytes": manifest["parquet_bytes"],
        "md5": file_md5(parquet),
        "rows": manifest["parquet_rows"],
        "sha256": manifest["parquet_sha256"],
        "manifest": manifest_of(parquet).name,
        "released": False,
    }


def local_parquet(entry: dict[str, Any], local_dir: Path) -> Path:
    """The local file of an entry whose object isn't in the bucket yet, checked."""
    uri = f"gs://{GCS_BUCKET}/{entry['object']}"
    if entry["manifest"] is None:
        raise RuntimeError(f"{uri} is missing, and it has no manifest to upload it by.")
    parquet = local_dir / entry["manifest"].replace(".manifest.json", ".parquet")
    if not parquet.exists():
        raise FileNotFoundError(
            f"{uri} is missing, and there is no local file to upload: {parquet}")
    found = describe(parquet)
    listed = {**entry, "first_day": str(entry["first_day"]), "last_day": str(entry["last_day"])}
    wrong = [f"  {key}: file {found[key]}, list {listed[key]}"
             for key in found if key != "released" and found[key] != listed[key]]
    if wrong:
        raise RuntimeError(f"{parquet} isn't the file in the list:\n" + "\n".join(wrong))
    return parquet


def stop_on_unlisted_files(entries: list[dict[str, Any]], local_dir: Path) -> None:
    """A file that was read again or is new, but isn't in the list, would be left out."""
    listed = {entry["sha256"] for entry in entries}
    for manifest_file in sorted(local_dir.glob("*.manifest.json")):
        if read_manifest(manifest_file)["parquet_sha256"] not in listed:
            raise RuntimeError(
                f"The file that {manifest_file} describes isn't in the list of files. Add "
                "it (--describe prints its entry), or move it out of the folder.")


# ---------------------------------------------------------------------------
# THE BUCKET
# ---------------------------------------------------------------------------
def is_in_bucket(bucket: storage.Bucket, entry: dict[str, Any]) -> bool:
    """False if the object is missing. Raises if it isn't the one in the list."""
    found = bucket.get_blob(entry["object"])
    if found is None:
        return False
    wrong = [f"  {name}: bucket {actual}, list {entry[name]}"
             for name, actual in (("bytes", found.size), ("md5", found.md5_hash))
             if actual != entry[name]]
    if wrong:
        raise RuntimeError(
            f"gs://{GCS_BUCKET}/{entry['object']} exists with other contents than the "
            "list says; nothing was changed.\n" + "\n".join(wrong))
    return True


def upload_new_files(entries: list[dict[str, Any]], local_dir: Path) -> None:
    """Upload what is missing. Every check on every file comes before the first upload."""
    bucket = storage.Client(project=PROJECT_ID).bucket(GCS_BUCKET)
    new = [entry for entry in entries if not is_in_bucket(bucket, entry)]
    local = [(entry, local_parquet(entry, local_dir)) for entry in new]
    for entry, parquet in local:
        # if_generation_match=0: refuse if the object has appeared in the meantime. An
        # object that exists is never overwritten.
        bucket.blob(entry["object"]).upload_from_filename(
            str(parquet), if_generation_match=0, checksum="md5")
        if not is_in_bucket(bucket, entry):
            raise RuntimeError(f"gs://{GCS_BUCKET}/{entry['object']} is missing after its upload.")
        print(f"uploaded gs://{GCS_BUCKET}/{entry['object']}")


# ---------------------------------------------------------------------------
# THE TABLE
# ---------------------------------------------------------------------------
def switch_statement(table_ref: str, uris: list[str]) -> str:
    listed = ", ".join(f"'{uri}'" for uri in uris)
    return (f"CREATE OR REPLACE EXTERNAL TABLE `{table_ref}`\n"
            f"OPTIONS (format = 'PARQUET', uris = [{listed}])")


def current_uris(client: bigquery.Client, table_ref: str) -> list[str]:
    try:
        config = client.get_table(table_ref).external_data_configuration
    except NotFound:
        return []
    return list(config.source_uris) if config else []


def attach(bq: bigquery.Client, dataset: str, entries: list[dict[str, Any]]) -> str:
    """Point the table at exactly these files and count its rows. Returns its name."""
    uris = [f"gs://{GCS_BUCKET}/{entry['object']}" for entry in entries]
    expected = sum(entry["rows"] for entry in entries)
    table_ref = f"{PROJECT_ID}.{dataset}.{TABLE}"

    old_uris = current_uris(bq, table_ref)
    if not old_uris:
        way_back = "There was no earlier file to point back to."
    elif sorted(old_uris) == sorted(uris):
        way_back = "The table already read these files before this run."
    else:
        way_back = ("To point the table back to what it read before, run:\n"
                    + switch_statement(table_ref, old_uris))

    # One statement, so the table exists at every moment.
    bq.query(switch_statement(table_ref, uris)).result()

    try:
        rows = next(iter(bq.query(
            f"SELECT COUNT(*) AS n FROM `{table_ref}`",
            job_config=bigquery.QueryJobConfig(use_query_cache=False),
        ).result())).n
    except Exception as exc:
        raise RuntimeError(
            f"{table_ref} was switched to {len(uris)} file(s), but its rows couldn't be "
            f"counted: {exc}\n{way_back}") from exc
    if rows != expected:
        raise RuntimeError(
            f"{table_ref} has {rows:,} rows after the switch to {len(uris)} file(s), but "
            f"the list says {expected:,}.\n{way_back}")
    return table_ref


def load_live() -> tuple[str, list[dict[str, Any]]]:
    """Attach every file in the list to the live table."""
    entries = read_file_list()
    if held := [entry["object"] for entry in entries if not entry["released"]]:
        raise RuntimeError(
            "The list marks these files as not released, so nothing was loaded into the "
            "live table: " + ", ".join(held))
    stop_on_unlisted_files(entries, LOCAL_DIR)
    print(f"TARGET: live ({PROJECT_ID}.{DATASET}.{TABLE}), {len(entries)} file(s)")
    upload_new_files(entries, LOCAL_DIR)
    return attach(bigquery.Client(project=PROJECT_ID), DATASET, entries), entries


def load_private(dataset: str, names: list[str], local_dir: Path) -> tuple[str, list[dict[str, Any]]]:
    """Attach the named files, and no others, to a table in a private dataset."""
    sys.path.insert(0, str(PROJECT_ROOT / "Bruin/scripts/private_build"))
    from private_ooni import check_private_dataset

    listed = read_file_list()
    by_name = {PurePosixPath(entry["object"]).name: entry for entry in listed}
    wanted = {PurePosixPath(name).name for name in names}
    if not wanted:
        raise RuntimeError("Name the files to attach (--file). Nothing was loaded.")
    if unknown := sorted(wanted - set(by_name)):
        raise RuntimeError(f"Not in the list of files: {', '.join(unknown)}. Nothing was loaded.")
    entries = [entry for name, entry in by_name.items() if name in wanted]
    check_periods(entries)
    stop_on_unlisted_files(listed, local_dir)

    bq = bigquery.Client(project=PROJECT_ID)
    check_private_dataset(bq, dataset)
    print(f"TARGET: private ({PROJECT_ID}.{dataset}.{TABLE}), {len(entries)} file(s)")
    upload_new_files(entries, local_dir)
    return attach(bq, dataset, entries), entries


def materialize() -> pd.DataFrame:
    env = require_staging()
    require_live()
    table_ref, entries = load_live()
    loaded_at = datetime.now(timezone.utc)
    return pd.DataFrame(
        [
            {
                "status": "success",
                "env": env,
                "gcs_uri": f"gs://{GCS_BUCKET}/{entry['object']}",
                "gcs_object": entry["object"],
                "table_ref": table_ref,
                "row_count": entry["rows"],
                "parquet_sha256": entry["sha256"],
                "loaded_at": loaded_at,
            }
            for entry in entries
        ]
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Load OONI files into a private dataset, or print a new file's list entry. "
                    "The live load runs through safe_materialize.py.")
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--target", choices=TARGETS)
    what.add_argument("--describe", type=Path, metavar="PARQUET",
                      help="print the entry for Bruin/config/ooni_files.json")
    parser.add_argument("--dataset", help="the private dataset")
    parser.add_argument("--file", action="append", default=[], metavar="OBJECT",
                        help="a file in the list, by its object name; can be repeated")
    parser.add_argument("--local-dir", type=Path, default=LOCAL_DIR,
                        help="where a new Parquet file and its manifest are")
    args = parser.parse_args(argv)

    if args.describe:
        print(json.dumps(describe(args.describe), indent=2))
        return
    if args.target == "live":
        parser.error(
            "the live table is loaded together with everything below it: "
            "OONI_LOAD_TARGET=live TARGET_ENV=staging python "
            "Bruin/scripts/safe_run/safe_materialize.py Bruin/assets/load/ooni_to_gcs.py")
    if not args.dataset:
        parser.error("--target private needs --dataset")
    try:
        table_ref, entries = load_private(args.dataset, args.file, args.local_dir)
    except (RuntimeError, OSError) as exc:
        raise SystemExit(f"\nFAILED: {exc}") from exc
    print(f"{table_ref}: {sum(entry['rows'] for entry in entries):,} rows from "
          f"{len(entries)} file(s)")


if __name__ == "__main__":
    main()
