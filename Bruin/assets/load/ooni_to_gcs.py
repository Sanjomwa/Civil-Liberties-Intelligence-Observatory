"""@bruin
name: load.ooni_to_gcs
type: python
image: python:3.12
connection: duckdb-parquet

tags:
  - publish_cloud
  - dataset_ooni

description: |
  Uploads canonical OONI Parquet to GCS and points the BigQuery external
  table used by staging models at it.
  Before the upload, the Parquet has to agree with its manifest (SHA-256, size,
  rows) and the manifest may list no bad files. Each version gets its own object
  name, so the file in use is never overwritten, and nothing is deleted. After the
  switch the table's rows are counted and compared with the manifest.

depends:
  - raw.ooni_conflict_measurements

materialization:
  type: table
  strategy: create+replace
@bruin"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow.parquet as pq
from google.api_core.exceptions import NotFound
from google.cloud import bigquery, storage

# Repo root, computed from this file's location (TD-134/TD-153 pattern)
PROJECT_ROOT = Path(__file__).resolve().parents[3]


PROJECT_ID = os.getenv(
    "GOOGLE_CLOUD_PROJECT",
    "encoded-joy-485413-k5"
)
GCS_BUCKET = "civil-liberties-data"
LOCAL_FILE = PROJECT_ROOT / "data/dev/ooni/ooni_measurements.parquet"
MANIFEST_FILE = LOCAL_FILE.with_suffix(".manifest.json")
DATASET = "civil_liberties_staging"
TABLE = "ooni_measurements"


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


def file_digest(path: Path, algorithm: str) -> hashlib._Hash:
    with open(path, "rb") as handle:
        return hashlib.file_digest(handle, algorithm)


def check_local_file(parquet: Path, manifest_file: Path) -> dict[str, Any]:
    """Return the manifest if the Parquet file is the complete one it describes."""
    if not parquet.exists():
        raise FileNotFoundError(f"Missing local OONI Parquet: {parquet}")
    if not manifest_file.exists():
        raise FileNotFoundError(
            f"Missing manifest: {manifest_file}. Nothing shows that the Parquet file is "
            "complete; make both again with raw.ooni_conflict_measurements or "
            "scripts/local_ingest_ooni.py.")

    try:
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise RuntimeError(f"{manifest_file} isn't readable JSON: {exc}") from exc
    needed = {"parquet_sha256", "parquet_bytes", "parquet_rows", "bad_files"}
    if missing := sorted(needed - set(manifest)):
        raise RuntimeError(f"{manifest_file} has no {', '.join(missing)}")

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


def upload_once(client: storage.Client, name: str, parquet: Path) -> None:
    """Upload under a name that is new. An object that exists is never overwritten."""
    bucket = client.bucket(GCS_BUCKET)
    existing = bucket.get_blob(name)
    if existing is None:
        # if_generation_match=0: refuse if the object has appeared in the meantime.
        bucket.blob(name).upload_from_filename(
            str(parquet), if_generation_match=0, checksum="md5")
        return

    md5 = base64.b64encode(file_digest(parquet, "md5").digest()).decode()
    if existing.size != parquet.stat().st_size or existing.md5_hash != md5:
        raise RuntimeError(
            f"gs://{GCS_BUCKET}/{name} exists with other contents; nothing was changed.")
    print(f"gs://{GCS_BUCKET}/{name} is already there with the same contents")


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


def materialize() -> pd.DataFrame:
    env = require_staging()
    manifest = check_local_file(LOCAL_FILE, MANIFEST_FILE)

    sha256 = manifest["parquet_sha256"]
    gcs_object = f"{env}/ooni/ooni_measurements_{sha256[:12]}.parquet"
    gcs_uri = f"gs://{GCS_BUCKET}/{gcs_object}"
    table_ref = f"{PROJECT_ID}.{DATASET}.{TABLE}"

    upload_once(storage.Client(project=PROJECT_ID), gcs_object, LOCAL_FILE)

    bq = bigquery.Client(project=PROJECT_ID)
    old_uris = current_uris(bq, table_ref)
    if not old_uris:
        way_back = "There was no earlier file to point back to."
    elif old_uris == [gcs_uri]:
        way_back = "The table already read this file before this run."
    else:
        way_back = ("To point the table back to the file it read before, run:\n"
                    + switch_statement(table_ref, old_uris))

    # One statement, so the table exists at every moment.
    bq.query(switch_statement(table_ref, [gcs_uri])).result()

    try:
        rows = next(iter(bq.query(
            f"SELECT COUNT(*) AS n FROM `{table_ref}`",
            job_config=bigquery.QueryJobConfig(use_query_cache=False),
        ).result())).n
    except Exception as exc:
        raise RuntimeError(
            f"{table_ref} was switched to {gcs_uri}, but its rows couldn't be "
            f"counted: {exc}\n{way_back}") from exc
    if rows != manifest["parquet_rows"]:
        raise RuntimeError(
            f"{table_ref} has {rows:,} rows after the switch to {gcs_uri}, but the "
            f"manifest says {manifest['parquet_rows']:,}.\n{way_back}")

    return pd.DataFrame(
        [
            {
                "status": "success",
                "env": env,
                "gcs_uri": gcs_uri,
                "gcs_object": gcs_object,
                "table_ref": table_ref,
                "row_count": rows,
                "parquet_sha256": sha256,
                "loaded_at": datetime.now(timezone.utc),
            }
        ]
    )
