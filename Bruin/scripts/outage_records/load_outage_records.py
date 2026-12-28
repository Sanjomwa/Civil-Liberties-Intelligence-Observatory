#!/usr/bin/env python3
"""
load_outage_records.py
======================
Loads outage records that were already downloaded (IODA outage events, the
alerts behind them, and Cloudflare Radar traffic anomalies, one country) into a
private BigQuery dataset (ADR-0021).

This code is public. The records are not: both sources restrict reuse. The
script therefore prints counts, dates and hashes only, and its error messages
name a file, a line and a column, never a value. It is a plain script and not a
Bruin asset, so no pipeline run can start it, and nothing in the pipeline or
the dashboard reads the dataset (tests/test_outage_records.py checks that).

USE
---
    python Bruin/scripts/outage_records/load_outage_records.py \\
        --country <ISO2> \\
        --ioda-events events.csv <sha256> \\
        --ioda-alerts alerts.csv <sha256> \\
        --ioda-manifest manifest.csv <sha256> \\
        --radar anomalies.csv <sha256> <retrieved at> \\
        [--radar another.csv <sha256> unknown] \\
        [--dry-run]

<retrieved at> is a UTC time such as 2026-01-31T09:30:00Z, taken from a record
of the download, or the word "unknown", which is stored as NULL. Never use the
file's modified time.

--dry-run makes every check, including the read-only checks on the dataset, and
writes nothing.

WHAT IT WRITES
--------------
Three tables in outage_records_private: ioda_events, ioda_alerts and
radar_anomalies. Each load replaces all three with exactly the rows in the files
named on the command line, so running it twice leaves the same rows. The load
jobs are free. The tables are replaced one after the other, in that order: if a
load fails, the tables before it are already new. Run it again.

Every source column is kept. BigQuery allows no dot in a column name, so the
alerts' entity.code is entity_code, and so on. Times become TIMESTAMP, and the
alerts' value and historyValue INT64. The columns added are:
  * source, source_file (which the IODA files already have), source_file_sha256,
    retrieved_at, loaded_at;
  * row_id: a hash of the record's own key, so it is the same on every load.
    IODA gives no ID. An event's key is entity, data source, method and start
    time; an alert's is entity type, entity code, data source, method and time.
    Radar's key is its uuid;
  * location (ioda_alerts): country/XX or asn/N, as ioda_events has it;
  * score_original (ioda_events): the score as written, because FLOAT64 can
    round.
For IODA, source_file is the raw API response the row came from, and its hash
and time come from the manifest. The CSV that was loaded is in extract_file and
extract_file_sha256. For Radar, source_file is the CSV.

An event's opening alert has the same location, datasource and method, a time
equal to the event's start, and a level that isn't normal.

WHEN IT REFUSES
---------------
It stops with a message and writes nothing when a file's hash is not the one
given; a header is not the expected one; a time, number or key does not parse;
an ID appears twice; a row is for another country; an IODA row's raw file is
not in the manifest, or was requested for another entity; an alert's level is
neither critical nor normal; an event has no opening alert; or the dataset
exists in another location or with a wider access list.

IODA's network rows do not say which country they belong to. They are kept, and
counted in the summary. Radar's network rows can have an empty location_code
and a registration country other than the one loaded: those are kept and
counted too.

ACCESS
------
The dataset is created with one entry in its access list, the project's owners.
Roles granted on the whole project still apply to it, as to every dataset.

Exit codes: 0 done; 1 refused, nothing written; 2 BigQuery failed.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import math
import os
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

DATASET = "outage_records_private"
DEFAULT_LOCATION = "us-central1"  # where the project's pipeline datasets are

EVENTS_HEADER = [
    "location", "start", "duration", "uncertainty", "method", "datasource",
    "status", "fraction", "score", "location_name", "overlaps_window",
    "source_file", "duplicate_of",
]
MANIFEST_HEADER = [
    "url", "http_status", "bytes", "sha256_gz", "request_time_utc", "file",
]
ALERTS_HEADER = [
    "datasource", "entity.code", "entity.name", "entity.type", "entity.subnames",
    "entity.attrs", "time", "level", "condition", "value", "historyValue",
    "method", "source_file", "duplicate_of",
]
RADAR_HEADER = [
    "uuid", "type", "status", "start_utc", "end_utc", "asn", "asn_name",
    "asn_location", "location_code", "location_name", "outage_id",
    "visible_in_data_sources", "found_by",
]

# (name, type, mode, description)
COMMON_SCHEMA = [
    ("source", "STRING", "REQUIRED", "IODA or CLOUDFLARE_RADAR."),
    ("source_file_sha256", "STRING", "REQUIRED", "SHA-256 of source_file."),
    ("loaded_at", "TIMESTAMP", "REQUIRED", "When this load ran."),
    ("row_id", "STRING", "REQUIRED",
     "SHA-256 of the source name and the record's own key. The same on every load."),
]
IODA_LOCATION = ("location", "STRING", "REQUIRED", "IODA entity: type/code.")
IODA_FILE_SCHEMA = [  # where an IODA row came from
    ("retrieved_at", "TIMESTAMP", "REQUIRED",
     "Request time of source_file, from the download manifest."),
    ("extract_file", "STRING", "REQUIRED", "CSV that was loaded."),
    ("extract_file_sha256", "STRING", "REQUIRED", "SHA-256 of extract_file."),
]
EVENTS_SCHEMA = [
    IODA_LOCATION,
    ("start", "TIMESTAMP", "REQUIRED", "Start of the event (source: Unix seconds)."),
    ("duration", "INT64", "REQUIRED", "Length of the event in seconds."),
    ("uncertainty", "STRING", "NULLABLE", "As in the source."),
    ("method", "STRING", "REQUIRED", "As in the source."),
    ("datasource", "STRING", "REQUIRED", "IODA data source."),
    ("status", "INT64", "REQUIRED", "As in the source."),
    ("fraction", "STRING", "NULLABLE", "As in the source."),
    ("score", "FLOAT64", "REQUIRED", "IODA's score. FLOAT64 can round it: see score_original."),
    ("score_original", "STRING", "REQUIRED", "The score exactly as in the file."),
    ("location_name", "STRING", "REQUIRED", "As in the source."),
    ("overlaps_window", "BOOL", "REQUIRED", "As in the source."),
    ("source_file", "STRING", "REQUIRED", "Raw IODA response the event came from."),
    ("duplicate_of", "STRING", "NULLABLE", "As in the source."),
] + IODA_FILE_SCHEMA
ALERTS_SCHEMA = [
    ("datasource", "STRING", "REQUIRED", "IODA data source."),
    ("entity_code", "STRING", "REQUIRED", "entity.code: country code or network number."),
    ("entity_name", "STRING", "REQUIRED", "entity.name, as in the source."),
    ("entity_type", "STRING", "REQUIRED", "entity.type: country or asn."),
    ("entity_subnames", "STRING", "NULLABLE", "entity.subnames, as in the source."),
    ("entity_attrs", "STRING", "NULLABLE", "entity.attrs, as in the source."),
    ("time", "TIMESTAMP", "REQUIRED", "Time of the alert (source: Unix seconds)."),
    ("level", "STRING", "REQUIRED", "critical or normal."),
    ("condition", "STRING", "REQUIRED", "As in the source."),
    ("value", "INT64", "REQUIRED", "The value at the alert's time."),
    ("historyValue", "INT64", "REQUIRED", "The usual value, to compare value with."),
    ("method", "STRING", "REQUIRED", "As in the source."),
    ("source_file", "STRING", "REQUIRED", "Raw IODA response the alert came from."),
    ("duplicate_of", "STRING", "NULLABLE", "As in the source."),
    IODA_LOCATION,
] + IODA_FILE_SCHEMA
RADAR_SCHEMA = [
    ("uuid", "STRING", "REQUIRED", "Radar's ID for the anomaly."),
    ("type", "STRING", "REQUIRED", "LOCATION (country) or AS (network)."),
    ("status", "STRING", "REQUIRED", "As in the source."),
    ("start_utc", "TIMESTAMP", "REQUIRED", "Start of the anomaly."),
    ("end_utc", "TIMESTAMP", "NULLABLE", "End of the anomaly."),
    ("asn", "INT64", "NULLABLE", "Network number, for AS rows."),
    ("asn_name", "STRING", "NULLABLE", "As in the source."),
    ("asn_location", "STRING", "NULLABLE",
     "Country the network is registered in; can differ from the country loaded."),
    ("location_code", "STRING", "NULLABLE", "Country code; can be empty for AS rows."),
    ("location_name", "STRING", "NULLABLE", "As in the source."),
    ("outage_id", "STRING", "NULLABLE", "As in the source."),
    ("visible_in_data_sources", "STRING", "REQUIRED", "As in the source."),
    ("found_by", "STRING", "REQUIRED", "The query that returned the record."),
    ("source_file", "STRING", "REQUIRED", "CSV that was loaded."),
    ("retrieved_at", "TIMESTAMP", "NULLABLE",
     "When the download finished, from a record of the download; NULL if there is none."),
]
TABLES = {
    "ioda_events": EVENTS_SCHEMA + COMMON_SCHEMA,
    "ioda_alerts": ALERTS_SCHEMA + COMMON_SCHEMA,
    "radar_anomalies": RADAR_SCHEMA + COMMON_SCHEMA,
}
ENTITY_CODES = {"country": "[A-Z]{2}", "asn": r"[1-9]\d*"}  # IODA's entity types
DATASET_DESCRIPTION = (
    "Outage records, held privately as a control (ADR-0021). They show that a connection "
    "was lost, not who caused it. IODA (Georgia Tech): no licence published, not to be "
    "redistributed. Cloudflare Radar: CC BY-NC 4.0. Not for the pipeline or the dashboard.")


class Refused(Exception):
    """The input or the dataset is not what was expected. Nothing was written."""


# --- Reading one value. Messages say where the problem is, never what it is. ---

class Row:
    """One CSV row, with parsers that name the file, line and column."""

    def __init__(self, file, line, values):
        self.file, self.line, self.values = file, line, values

    def refuse(self, column, problem):
        raise Refused(f"{self.file} line {self.line}: {column} {problem}")

    def optional(self, column):
        return self.values[column] or None

    def text(self, column):
        value = self.values[column]
        if not value.strip():
            self.refuse(column, "is empty")
        return value

    def matching(self, column, pattern, what):
        value = self.text(column)
        if not re.fullmatch(pattern, value, re.ASCII):
            self.refuse(column, f"is not {what}")
        return value

    def whole_number(self, column):
        return int(self.matching(column, r"0|[1-9]\d{0,17}", "a whole number"))

    def decimal(self, column):
        value = float(self.matching(
            column, r"-?\d+(\.\d+)?([eE][+-]?\d+)?", "a number"))
        if not math.isfinite(value):
            self.refuse(column, "is not a finite number")
        return value

    def boolean(self, column):
        return self.matching(column, "true|false", "true or false") == "true"

    def utc_time(self, column):
        try:
            return parse_utc(self.text(column))
        except ValueError:
            self.refuse(column, "is not a UTC time like 2026-01-31T09:30:00Z")

    def unix_time(self, column):
        seconds = self.whole_number(column)
        try:
            return iso(datetime.fromtimestamp(seconds, timezone.utc))
        except (ValueError, OverflowError, OSError):
            self.refuse(column, "is not a time in Unix seconds")


def iso(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc(value):
    """Return the time in one fixed form, or raise ValueError."""
    if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", value, re.ASCII):
        raise ValueError("not a UTC time")
    return iso(datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ"))


def read_rows(path, expected_sha256, header):
    """Check the file's hash and header, and return its rows.

    The bytes that are hashed are the bytes that are parsed.
    """
    path = Path(path)
    try:
        data = path.read_bytes()
    except OSError as error:
        raise Refused(f"{path.name}: can't be read ({error.strerror})") from None
    if hashlib.sha256(data).hexdigest() != expected_sha256.lower():
        raise Refused(f"{path.name}: its SHA-256 is not the one given")
    try:
        reader = csv.reader(io.StringIO(data.decode("utf-8"), newline=""), strict=True)
        if next(reader, None) != header:
            raise Refused(f"{path.name}: the header is not the expected one")
        rows = []
        for values in reader:
            if len(values) != len(header):
                raise Refused(f"{path.name} line {reader.line_num}: "
                              f"{len(values)} fields, expected {len(header)}")
            rows.append(Row(path.name, reader.line_num, dict(zip(header, values))))
    except UnicodeDecodeError:
        raise Refused(f"{path.name}: is not UTF-8 text") from None
    except csv.Error:
        raise Refused(f"{path.name}: is not valid CSV") from None
    if not rows:
        raise Refused(f"{path.name}: has no rows")
    return rows


def make_row_id(source, *key):
    return hashlib.sha256("\x1f".join((source, *key)).encode("utf-8")).hexdigest()


# --- The two sources ---

def read_manifest(path, sha256):
    """Map each raw IODA file to its hash, request time and requested entity."""
    files = {}
    for row in read_rows(path, sha256, MANIFEST_HEADER):
        name = row.optional("file")
        if name is None:  # a request that saved no file
            continue
        if name in files:
            row.refuse("file", "appears twice")
        query = parse_qs(urlsplit(row.text("url")).query)
        files[name] = {
            "sha256": row.matching("sha256_gz", r"[0-9a-f]{64}", "a SHA-256"),
            "retrieved_at": row.utc_time("request_time_utc"),
            "entity": "/".join(query.get(k, [""])[0] for k in ("entityType", "entityCode")),
        }
    return files


def raw_file(row, files, location):
    """Return the manifest's entry for the raw response an IODA row came from."""
    raw = files.get(row.text("source_file"))
    if raw is None:
        row.refuse("source_file", "is not in the manifest")
    if raw["entity"] != location:
        row.refuse("source_file", "was requested for another entity")
    return raw


def ioda_provenance(row, raw, extract, loaded_at, row_id):
    """The columns that say where an IODA row came from."""
    path, sha256 = extract
    return {
        "source_file": row.values["source_file"],
        "retrieved_at": raw["retrieved_at"],
        "extract_file": Path(path).name,
        "extract_file_sha256": sha256.lower(),
        "source": "IODA",
        "source_file_sha256": raw["sha256"],
        "loaded_at": loaded_at,
        "row_id": row_id,
    }


def read_ioda_events(extract, files, country, loaded_at):
    """Return (row, record) pairs; the row says where a later check failed."""
    events, seen = [], set()
    for row in read_rows(*extract, EVENTS_HEADER):
        location = row.matching(
            "location", r"country/[A-Z]{2}|asn/[1-9]\d*", "a country or network key")
        if location.startswith("country/") and location != f"country/{country}":
            row.refuse("location", "is another country")
        raw = raw_file(row, files, location)
        start = row.unix_time("start")
        method, datasource = row.text("method"), row.text("datasource")
        row_id = make_row_id("IODA", location, datasource, method, start)
        if row_id in seen:
            row.refuse("location, datasource, method and start", "appear twice")
        seen.add(row_id)
        events.append((row, {
            "location": location,
            "start": start,
            "duration": row.whole_number("duration"),
            "uncertainty": row.optional("uncertainty"),
            "method": method,
            "datasource": datasource,
            "status": row.whole_number("status"),
            "fraction": row.optional("fraction"),
            "score": row.decimal("score"),
            "score_original": row.values["score"],
            "location_name": row.text("location_name"),
            "overlaps_window": row.boolean("overlaps_window"),
            "duplicate_of": row.optional("duplicate_of"),
            **ioda_provenance(row, raw, extract, loaded_at, row_id),
        }))
    return events


def read_ioda_alerts(extract, files, country, loaded_at):
    records, seen = [], set()
    for row in read_rows(*extract, ALERTS_HEADER):
        kind = row.matching("entity.type", "country|asn", "country or asn")
        code = row.matching("entity.code", ENTITY_CODES[kind], "a code for its entity.type")
        if kind == "country" and code != country:
            row.refuse("entity.code", "is another country")
        location = f"{kind}/{code}"
        raw = raw_file(row, files, location)
        moment = row.unix_time("time")
        method, datasource = row.text("method"), row.text("datasource")
        row_id = make_row_id("IODA", "alert", kind, code, datasource, method, moment)
        if row_id in seen:
            row.refuse("entity.type, entity.code, datasource, method and time", "appear twice")
        seen.add(row_id)
        records.append({
            "datasource": datasource,
            "entity_code": code,
            "entity_name": row.text("entity.name"),
            "entity_type": kind,
            "entity_subnames": row.optional("entity.subnames"),
            "entity_attrs": row.optional("entity.attrs"),
            "time": moment,
            "level": row.matching("level", "critical|normal", "critical or normal"),
            "condition": row.text("condition"),
            "value": row.whole_number("value"),
            "historyValue": row.whole_number("historyValue"),
            "method": method,
            "duplicate_of": row.optional("duplicate_of"),
            "location": location,
            **ioda_provenance(row, raw, extract, loaded_at, row_id),
        })
    return records


def check_opening_alerts(events, alerts):
    """Refuse an event without the alert that opened it.

    No two alerts share an entity, data source, method and time, so an event can't
    have more than one.
    """
    opening = {(a["location"], a["datasource"], a["method"], a["time"])
               for a in alerts if a["level"] != "normal"}
    for row, event in events:
        if (event["location"], event["datasource"], event["method"],
                event["start"]) not in opening:
            row.refuse("location, datasource, method and start",
                       "have no alert that isn't normal")


def read_radar(files, country, loaded_at):
    records, seen = [], set()
    for path, sha256, retrieved in files:
        retrieved_at = None
        if retrieved != "unknown":
            try:
                retrieved_at = parse_utc(retrieved)
            except ValueError:
                raise Refused(f"{Path(path).name}: the time it was retrieved must be a UTC "
                              "time like 2026-01-31T09:30:00Z, or unknown") from None
        for row in read_rows(path, sha256, RADAR_HEADER):
            uuid = row.matching(
                "uuid", r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", "a UUID")
            row_id = make_row_id("CLOUDFLARE_RADAR", uuid)
            if row_id in seen:
                row.refuse("uuid", "appears twice")
            seen.add(row_id)
            kind = row.matching("type", "LOCATION|AS", "LOCATION or AS")
            code = row.text("location_code") if kind == "LOCATION" \
                else row.optional("location_code")
            if code is not None and code != country:
                row.refuse("location_code", "is another country")
            asn = row.whole_number("asn") if kind == "AS" or row.optional("asn") else None
            records.append({
                "uuid": uuid,
                "type": kind,
                "status": row.text("status"),
                "start_utc": row.utc_time("start_utc"),
                "end_utc": row.utc_time("end_utc") if row.optional("end_utc") else None,
                "asn": asn,
                "asn_name": row.optional("asn_name"),
                "asn_location": row.optional("asn_location"),
                "location_code": code,
                "location_name": row.optional("location_name"),
                "outage_id": row.optional("outage_id"),
                "visible_in_data_sources": row.text("visible_in_data_sources"),
                "found_by": row.text("found_by"),
                "source_file": Path(path).name,
                "retrieved_at": retrieved_at,
                "source": "CLOUDFLARE_RADAR",
                "source_file_sha256": sha256.lower(),
                "loaded_at": loaded_at,
                "row_id": row_id,
            })
    return records


def summarise_ioda(table, records, column):
    kinds = Counter(r["location"].split("/")[0] for r in records)
    return [
        f"{table}: {len(records)} rows; {column}s {min(r[column] for r in records)} "
        f"to {max(r[column] for r in records)}",
        f"  {kinds['country']} country rows; {kinds['asn']} network rows, which "
        "don't state a country",
        f"  from {len({r['source_file'] for r in records})} raw files, all in the manifest",
    ]


def summarise(events, alerts, radar, country):
    """Counts and dates only: this text can end up in a log."""
    levels = Counter(r["level"] for r in alerts)
    networks = [r for r in radar if r["type"] == "AS"]
    return [
        *summarise_ioda("ioda_events", events, "start"),
        *summarise_ioda("ioda_alerts", alerts, "time"),
        f"  {levels['critical']} critical, {levels['normal']} normal; "
        "every event has its opening alert",
        f"radar_anomalies: {len(radar)} rows; starts {min(r['start_utc'] for r in radar)} "
        f"to {max(r['start_utc'] for r in radar)}",
        f"  {len(networks)} network rows: "
        f"{sum(r['location_code'] is None for r in networks)} with no location_code, "
        f"{sum(r['asn_location'] not in (None, country) for r in networks)} "
        "registered in another country",
        f"  {sum(r['retrieved_at'] is None for r in radar)} rows with no retrieval time",
    ]


# --- BigQuery ---

def access_list(dataset):
    return sorted((e.role or "", e.entity_type or "", str(e.entity_id))
                  for e in dataset.access_entries)


OWNERS_ONLY = [("OWNER", "specialGroup", "projectOwners")]


def check_dataset(client, location):
    """Return True if the dataset exists and is safe to use, False if it is absent."""
    from google.api_core.exceptions import NotFound

    try:
        dataset = client.get_dataset(f"{client.project}.{DATASET}")
    except NotFound:
        return False
    if dataset.location.lower() != location.lower():
        raise Refused(f"{DATASET} exists in another location ({dataset.location})")
    if access_list(dataset) != OWNERS_ONLY:
        raise Refused(f"{DATASET} can be read by more than the project's owners; "
                      "correct its access list first")
    if dataset.default_table_expiration_ms:
        raise Refused(f"{DATASET} deletes its tables after a set time")
    return True


def create_dataset(client, location):
    from google.cloud import bigquery

    dataset = bigquery.Dataset(f"{client.project}.{DATASET}")
    dataset.location = location
    dataset.description = DATASET_DESCRIPTION
    dataset.access_entries = [
        bigquery.AccessEntry(role=role, entity_type=kind, entity_id=who)
        for role, kind, who in OWNERS_ONLY]
    client.create_dataset(dataset)
    if not check_dataset(client, location):  # read back what BigQuery stored
        raise RuntimeError(f"{DATASET} was not found after it was created")


def load_table(client, name, records):
    """Replace one table with these rows, and check the count BigQuery stored."""
    from google.cloud import bigquery

    config = bigquery.LoadJobConfig(
        schema=[bigquery.SchemaField(column, kind, mode=mode, description=text)
                for column, kind, mode, text in TABLES[name]],
        write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
    )
    table = f"{client.project}.{DATASET}.{name}"
    client.load_table_from_json(records, table, job_config=config).result()
    stored = client.get_table(table).num_rows
    if stored != len(records):
        raise RuntimeError(f"{name} holds {stored} rows, expected {len(records)}")


def make_client(project):
    from google.cloud import bigquery

    return bigquery.Client(project=project)


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Load downloaded outage records into a private BigQuery dataset.")
    parser.add_argument("--country", required=True, help="two-letter code, in capitals")
    parser.add_argument("--ioda-events", required=True, nargs=2, metavar=("FILE", "SHA256"))
    parser.add_argument("--ioda-alerts", required=True, nargs=2, metavar=("FILE", "SHA256"))
    parser.add_argument("--ioda-manifest", required=True, nargs=2, metavar=("FILE", "SHA256"))
    parser.add_argument("--radar", required=True, nargs=3, action="append",
                        metavar=("FILE", "SHA256", "RETRIEVED_AT"),
                        help="can be repeated; RETRIEVED_AT is a UTC time or 'unknown'")
    parser.add_argument("--project-id",
                        default=os.environ.get("GOOGLE_CLOUD_PROJECT")
                        or os.environ.get("GCP_PROJECT_ID"))
    parser.add_argument("--location", default=DEFAULT_LOCATION)
    parser.add_argument("--dry-run", action="store_true", help="check everything, write nothing")
    args = parser.parse_args(argv)
    if not re.fullmatch("[A-Z]{2}", args.country):
        parser.error("--country must be a two-letter code in capitals")
    if not args.project_id:
        parser.error("pass --project-id or set GOOGLE_CLOUD_PROJECT")
    return args


def main(argv=None):
    args = parse_args(argv)
    loaded_at = iso(datetime.now(timezone.utc))
    try:
        files = read_manifest(*args.ioda_manifest)
        events = read_ioda_events(args.ioda_events, files, args.country, loaded_at)
        alerts = read_ioda_alerts(args.ioda_alerts, files, args.country, loaded_at)
        check_opening_alerts(events, alerts)
        events = [record for _, record in events]
        radar = read_radar(args.radar, args.country, loaded_at)
        print("\n".join(summarise(events, alerts, radar, args.country)))
        client = make_client(args.project_id)
        exists = check_dataset(client, args.location)
        if args.dry_run:
            print(f"Dry run: every check passed, nothing written. {DATASET} "
                  + ("exists." if exists else "doesn't exist yet."))
            return 0
        if not exists:
            create_dataset(client, args.location)
            print(f"Created {DATASET} in {args.location}, readable by the project's owners.")
    except Refused as problem:
        print(f"REFUSED, nothing written. {problem}", file=sys.stderr)
        return 1
    except Exception as error:  # BigQuery or sign-in; the text could quote a request
        print(f"FAILED before loading any row: {type(error).__name__}", file=sys.stderr)
        return 2
    for name, records in zip(TABLES, (events, alerts, radar)):
        try:
            load_table(client, name, records)
        except Exception as error:  # BigQuery's message can quote a row
            print(f"FAILED while loading {name}: {type(error).__name__}. "
                  "Run the same command again.", file=sys.stderr)
            return 2
        print(f"Loaded {DATASET}.{name}: {len(records)} rows.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
