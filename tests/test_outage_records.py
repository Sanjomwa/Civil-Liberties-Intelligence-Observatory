"""Tests for load_outage_records.py (ADR-0021), and the guard that keeps its
private dataset out of the pipeline, the dashboard and the report writer.

Offline: a fake BigQuery client stands in throughout. Every row is invented.
The country is "ZZ" and the networks are from the range reserved for examples
(RFC 5398); none of it comes from IODA or Cloudflare.
"""

import csv
import hashlib
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Bruin" / "scripts" / "outage_records"))

import load_outage_records as lor  # noqa: E402

SHA_A, SHA_B, SHA_C, SHA_D = "a" * 64, "b" * 64, "c" * 64, "d" * 64
RAW_COUNTRY, RAW_NETWORK = "country_ZZ__events.json.gz", "asn_64500__events.json.gz"
ALERTS_COUNTRY, ALERTS_NETWORK = "country_ZZ__alerts.json.gz", "asn_64500__alerts.json.gz"
RETRIEVED = "2001-02-03T04:05:06Z"


def event(**changes):
    row = {
        "location": "country/ZZ", "start": "1000000020", "duration": "600",
        "uncertainty": "", "method": "median", "datasource": "invented-a",
        "status": "0", "fraction": "", "score": "12.3400",
        "location_name": "Zedland", "overlaps_window": "false",
        "source_file": RAW_COUNTRY, "duplicate_of": "",
    }
    return {**row, **changes}


def network_event(**changes):
    return event(**{"location": "asn/64500", "location_name": "Invented Net",
                    "source_file": RAW_NETWORK, **changes})


def alert(**changes):
    row = {
        "datasource": "invented-a", "entity.code": "ZZ", "entity.name": "Zedland",
        "entity.type": "country", "entity.subnames": "[]", "entity.attrs": "{}",
        "time": "1000000020", "level": "critical", "condition": "< 0.9912",
        "value": "41237", "historyValue": "98765", "method": "median",
        "source_file": ALERTS_COUNTRY, "duplicate_of": "",
    }
    return {**row, **changes}


def network_alert(**changes):
    return alert(**{"entity.type": "asn", "entity.code": "64500",
                    "entity.name": "Invented Net", "source_file": ALERTS_NETWORK, **changes})


def recovery_alert(**changes):
    return alert(**{"level": "normal", "time": "1000000620", **changes})


def opening_alert(of):
    """The alert that opened an invented event."""
    kind, _, code = of["location"].partition("/")
    build = network_alert if kind == "asn" else alert
    return build(**{"entity.type": kind, "entity.code": code, "time": of["start"],
                    "datasource": of["datasource"], "method": of["method"]})


def manifest_row(**changes):
    row = {
        "url": "https://ioda.example/events?entityType=country&entityCode=ZZ&from=1",
        "http_status": "200", "bytes": "10", "sha256_gz": SHA_A,
        "request_time_utc": "2001-01-01T00:00:01Z", "file": RAW_COUNTRY,
    }
    return {**row, **changes}


NETWORK_MANIFEST = manifest_row(
    url="https://ioda.example/events?entityType=asn&entityCode=64500&from=1",
    sha256_gz=SHA_B, request_time_utc="2001-01-01T00:00:02Z", file=RAW_NETWORK)
ALERTS_MANIFEST = manifest_row(
    url="https://ioda.example/alerts?entityType=country&entityCode=ZZ&from=1",
    sha256_gz=SHA_C, request_time_utc="2001-01-01T00:00:03Z", file=ALERTS_COUNTRY)
NETWORK_ALERTS_MANIFEST = manifest_row(
    url="https://ioda.example/alerts?entityType=asn&entityCode=64500&from=1",
    sha256_gz=SHA_D, request_time_utc="2001-01-01T00:00:04Z", file=ALERTS_NETWORK)
FAILED_REQUEST = manifest_row(http_status="0", sha256_gz="", file="")


def anomaly(number=1, **changes):
    row = {
        "uuid": f"00000000-0000-4000-8000-{number:012d}", "type": "LOCATION",
        "status": "VERIFIED", "start_utc": "2001-03-01T10:00:00Z",
        "end_utc": "2001-03-01T11:00:00Z", "asn": "", "asn_name": "",
        "asn_location": "", "location_code": "ZZ", "location_name": "Zedland",
        "outage_id": "", "visible_in_data_sources": "X;Y", "found_by": "location",
    }
    return {**row, **changes}


def network_anomaly(number=2, **changes):
    return anomaly(number, **{
        "type": "AS", "asn": "64501", "asn_name": "INVENTED", "asn_location": "ZZ",
        "location_code": "", "location_name": "", "found_by": "asn64501", **changes})


class Inputs:
    """Writes the invented files and builds the command line for them."""

    def __init__(self, folder):
        self.folder = folder
        self.events = [event(), network_event()]
        self.alerts = None  # None: the alerts that match self.events
        self.manifest = [FAILED_REQUEST, manifest_row(), NETWORK_MANIFEST,
                         ALERTS_MANIFEST, NETWORK_ALERTS_MANIFEST]
        self.radar = [[anomaly(1), network_anomaly(2)],
                      [network_anomaly(3, asn="64502", asn_location="YY")]]
        self.retrieved = [RETRIEVED, "unknown"]
        self.headers = {"events": lor.EVENTS_HEADER, "alerts": lor.ALERTS_HEADER,
                        "manifest": lor.MANIFEST_HEADER,
                        "radar0": lor.RADAR_HEADER, "radar1": lor.RADAR_HEADER}
        self.hashes = {}
        self.country = "ZZ"

    def file(self, name, rows):
        text = io.StringIO()
        writer = csv.writer(text, lineterminator="\n")
        writer.writerow(self.headers[name])
        writer.writerows(row.values() for row in rows)
        path = self.folder / f"{name}.csv"
        path.write_text(text.getvalue(), encoding="utf-8")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        return [str(path), self.hashes.get(name, digest)]

    def default_alerts(self):
        """The opening alert of each event (lines 2 and 3), then one recovery (line 4)."""
        return [*map(opening_alert, self.events), recovery_alert()]

    def argv(self, *extra):
        alerts = self.default_alerts() if self.alerts is None else self.alerts
        argv = ["--country", self.country, "--project-id", "proj",
                "--ioda-events", *self.file("events", self.events),
                "--ioda-alerts", *self.file("alerts", alerts),
                "--ioda-manifest", *self.file("manifest", self.manifest)]
        for i, rows in enumerate(self.radar):
            argv += ["--radar", *self.file(f"radar{i}", rows), self.retrieved[i]]
        return argv + list(extra)


class FakeClient:
    """Keeps datasets and tables in memory, and records every write."""

    project = "proj"

    def __init__(self, dataset=None):
        self.dataset, self.tables, self.writes, self.configs = dataset, {}, [], {}
        self.fail_on, self.lose_rows = None, 0

    def get_dataset(self, name):
        assert name == f"proj.{lor.DATASET}"
        if self.dataset is None:
            from google.api_core.exceptions import NotFound
            raise NotFound("no such dataset")
        return self.dataset

    def create_dataset(self, dataset):
        self.writes.append("create")
        self.dataset = dataset

    def load_table_from_json(self, records, table, job_config):
        name = table.rsplit(".", 1)[1]
        assert table == f"proj.{lor.DATASET}.{name}"
        self.writes.append(name)
        if name == self.fail_on:
            raise RuntimeError(f"bad row: {records[0]}")
        records = json.loads(json.dumps(records))  # as BigQuery would receive them
        if job_config.write_disposition != "WRITE_TRUNCATE":
            records = self.tables.get(name, []) + records
        self.tables[name] = records[self.lose_rows:]
        self.configs[name] = job_config
        return SimpleNamespace(result=lambda: None)

    def get_table(self, table):
        return SimpleNamespace(num_rows=len(self.tables[table.rsplit(".", 1)[1]]))


@pytest.fixture
def inputs(tmp_path):
    return Inputs(tmp_path)


@pytest.fixture
def client(monkeypatch):
    fake = FakeClient()
    monkeypatch.setattr(lor, "make_client", lambda project: fake)
    return fake


def existing_dataset(**changes):
    entry = SimpleNamespace(role="OWNER", entity_type="specialGroup", entity_id="projectOwners")
    return SimpleNamespace(**{"location": lor.DEFAULT_LOCATION, "access_entries": [entry],
                              "default_table_expiration_ms": None, **changes})


# --- A good load ---

def test_load_keeps_every_row_and_value(inputs, client):
    assert lor.main(inputs.argv()) == 0
    country, network = client.tables["ioda_events"]
    expected = {
        "source": "IODA", "location": "country/ZZ", "start": "2001-09-09T01:47:00Z",
        "duration": 600, "uncertainty": None, "method": "median",
        "datasource": "invented-a", "status": 0, "fraction": None, "score": 12.34,
        "score_original": "12.3400", "location_name": "Zedland", "overlaps_window": False,
        "source_file": RAW_COUNTRY, "source_file_sha256": SHA_A, "duplicate_of": None,
        "retrieved_at": "2001-01-01T00:00:01Z", "extract_file": "events.csv",
        "extract_file_sha256": hashlib.sha256(
            (inputs.folder / "events.csv").read_bytes()).hexdigest(),
    }
    assert {k: country[k] for k in expected} == expected
    # The second event carries its own raw file's hash and time, not the first one's.
    assert (network["source_file"], network["source_file_sha256"], network["retrieved_at"]) \
        == (RAW_NETWORK, SHA_B, "2001-01-01T00:00:02Z")

    first, second, third = client.tables["radar_anomalies"]
    assert (first["start_utc"], first["end_utc"], first["asn"], first["location_code"]) \
        == ("2001-03-01T10:00:00Z", "2001-03-01T11:00:00Z", None, "ZZ")
    assert (second["asn"], second["location_code"], second["retrieved_at"]) \
        == (64501, None, RETRIEVED)
    assert (third["asn_location"], third["retrieved_at"], third["source_file"]) \
        == ("YY", None, "radar1.csv")
    assert first["source_file_sha256"] == second["source_file_sha256"] \
        != third["source_file_sha256"]


def test_load_keeps_every_alert(inputs, client):
    assert lor.main(inputs.argv()) == 0
    country, network, recovery = client.tables["ioda_alerts"]
    expected = {
        "source": "IODA", "location": "country/ZZ", "datasource": "invented-a",
        "entity_code": "ZZ", "entity_name": "Zedland", "entity_type": "country",
        "entity_subnames": "[]", "entity_attrs": "{}", "time": "2001-09-09T01:47:00Z",
        "level": "critical", "condition": "< 0.9912", "value": 41237, "historyValue": 98765,
        "method": "median", "duplicate_of": None, "source_file": ALERTS_COUNTRY,
        "source_file_sha256": SHA_C, "retrieved_at": "2001-01-01T00:00:03Z",
        "extract_file": "alerts.csv",
        "extract_file_sha256": hashlib.sha256(
            (inputs.folder / "alerts.csv").read_bytes()).hexdigest(),
    }
    assert {k: country[k] for k in expected} == expected
    assert (network["location"], network["source_file"], network["source_file_sha256"],
            network["retrieved_at"]) \
        == ("asn/64500", ALERTS_NETWORK, SHA_D, "2001-01-01T00:00:04Z")
    assert recovery["level"] == "normal"


def test_each_event_joins_its_opening_alert(inputs, client):
    assert lor.main(inputs.argv()) == 0
    for event_row in client.tables["ioda_events"]:
        matches = [a for a in client.tables["ioda_alerts"] if a["level"] != "normal"
                   and (a["location"], a["datasource"], a["method"], a["time"])
                   == tuple(event_row[k] for k in ("location", "datasource", "method", "start"))]
        assert len(matches) == 1


def test_alert_row_id_is_the_source_the_word_alert_and_the_five_key_columns(inputs, client):
    assert lor.main(inputs.argv()) == 0
    country, network = client.tables["ioda_alerts"][:2]
    for row, kind, code in ((country, "country", "ZZ"), (network, "asn", "64500")):
        key = ["IODA", "alert", kind, code, "invented-a", "median", "2001-09-09T01:47:00Z"]
        assert row["row_id"] == hashlib.sha256("\x1f".join(key).encode()).hexdigest()


def test_records_match_the_schema(inputs, client):
    assert lor.main(inputs.argv()) == 0
    source_columns = {"ioda_events": lor.EVENTS_HEADER, "radar_anomalies": lor.RADAR_HEADER,
                      "ioda_alerts": [c.replace(".", "_") for c in lor.ALERTS_HEADER]}
    added = {"source", "source_file", "source_file_sha256", "retrieved_at", "loaded_at", "row_id"}
    assert set(client.tables) == set(source_columns)
    alert_types = {f.name: f.field_type for f in client.configs["ioda_alerts"].schema}
    assert (alert_types["time"], alert_types["value"], alert_types["historyValue"]) \
        == ("TIMESTAMP", "INT64", "INT64")
    assert not any("." in name for name in alert_types)
    # ioda_alerts has the columns ioda_events adds, so the two tables join.
    assert {"location", "extract_file", "extract_file_sha256"} <= set(alert_types)
    for name, records in client.tables.items():
        schema = client.configs[name].schema
        names = [field.name for field in schema]
        assert len(names) == len(set(names))
        assert set(source_columns[name]) | added <= set(names)
        for record in records:
            assert set(record) == set(names)
            for field in schema:
                assert field.mode == "NULLABLE" or record[field.name] is not None


def test_end_time_can_be_missing(inputs, client):
    inputs.radar[0][0] = anomaly(1, end_utc="")
    assert lor.main(inputs.argv()) == 0
    assert client.tables["radar_anomalies"][0]["end_utc"] is None


def test_running_twice_leaves_the_same_rows(inputs, client, monkeypatch):
    def without_load_time():
        return {name: [{k: v for k, v in row.items() if k != "loaded_at"} for row in rows]
                for name, rows in client.tables.items()}

    assert lor.main(inputs.argv()) == 0
    first = without_load_time()
    # A later load, from a renamed file with the rows in another order.
    inputs.events.reverse()
    assert lor.main(inputs.argv()) == 0
    second = without_load_time()
    assert {n: len(r) for n, r in second.items()} \
        == {"ioda_events": 2, "ioda_alerts": 3, "radar_anomalies": 3}
    assert second["radar_anomalies"] == first["radar_anomalies"]
    for name in first:
        assert {r["row_id"] for r in second[name]} == {r["row_id"] for r in first[name]}
    assert client.writes.count("create") == 1


@pytest.mark.parametrize("change", [
    {"location": "asn/64500", "source_file": RAW_NETWORK},
    {"start": "1000000080"}, {"datasource": "invented-b"}, {"method": "other"},
])
def test_row_id_separates_events_that_differ_in_one_key_part(inputs, client, change):
    inputs.events = [event(), event(**change)]
    assert lor.main(inputs.argv()) == 0
    assert len({r["row_id"] for r in client.tables["ioda_events"]}) == 2


@pytest.mark.parametrize("change", [
    {"time": "1000000680"}, {"datasource": "invented-b"}, {"method": "other"},
    {"entity.type": "asn", "entity.code": "64500", "source_file": ALERTS_NETWORK},
])
def test_row_id_separates_alerts_that_differ_in_one_key_part(inputs, client, change):
    inputs.alerts = [*inputs.default_alerts(), recovery_alert(**change)]
    assert lor.main(inputs.argv()) == 0
    assert len({r["row_id"] for r in client.tables["ioda_alerts"]}) == 4


def test_alerts_file_is_required(inputs, client, capsys):
    argv = inputs.argv()
    at = argv.index("--ioda-alerts")
    del argv[at:at + 3]
    with pytest.raises(SystemExit):
        lor.main(argv)
    assert "--ioda-alerts" in capsys.readouterr().err and client.writes == []


def test_dataset_is_created_for_owners_only(inputs, client):
    assert lor.main(inputs.argv()) == 0
    assert client.writes == ["create", "ioda_events", "ioda_alerts", "radar_anomalies"]
    assert client.dataset.location == lor.DEFAULT_LOCATION
    assert lor.access_list(client.dataset) == [("OWNER", "specialGroup", "projectOwners")]


def test_dry_run_writes_nothing(inputs, client, capsys):
    assert lor.main(inputs.argv("--dry-run")) == 0
    assert client.writes == [] and client.dataset is None
    out = capsys.readouterr().out
    assert "ioda_events: 2 rows" in out and "radar_anomalies: 3 rows" in out
    assert "ioda_alerts: 3 rows; times 2001-09-09T01:47:00Z to 2001-09-09T01:57:00Z" in out
    assert "2 critical, 1 normal; every event has its opening alert" in out
    assert "2 network rows: 2 with no location_code, 1 registered in another country" in out
    assert "1 rows with no retrieval time" in out


def test_summary_prints_no_values(inputs, client, capsys):
    assert lor.main(inputs.argv()) == 0
    printed = "".join(capsys.readouterr())
    for value in ("64500", "64501", "INVENTED", "Invented Net", "Zedland", "12.34",
                  "00000000-0000", "41237", "98765", "0.9912"):
        assert value not in printed


# --- Refusals: exit code 1, a message that names the place, nothing written ---

def refuse(inputs, client, capsys, message, *, secret=None):
    assert lor.main(inputs.argv()) == 1
    error = capsys.readouterr().err
    assert error.startswith("REFUSED, nothing written.") and message in error
    assert secret is None or secret not in error
    assert client.writes == []


@pytest.mark.parametrize("name", ["events", "alerts", "manifest", "radar0", "radar1"])
def test_refuses_a_wrong_hash(inputs, client, capsys, name):
    inputs.hashes[name] = "0" * 64
    refuse(inputs, client, capsys, f"{name}.csv: its SHA-256 is not the one given")


@pytest.mark.parametrize("name", ["events", "alerts", "manifest", "radar0", "radar1"])
@pytest.mark.parametrize("change", ["renamed", "reordered"])
def test_refuses_an_unexpected_header(inputs, client, capsys, name, change):
    header = list(inputs.headers[name])
    header = ["other"] + header[1:] if change == "renamed" else header[::-1]
    inputs.headers[name] = header
    refuse(inputs, client, capsys, f"{name}.csv: the header is not the expected one")


@pytest.mark.parametrize("column, value", [
    ("start", "yesterday"), ("start", ""), ("start", "1000000020.5"),
    ("start", "1000000020000"),  # milliseconds
    ("duration", "ten"), ("duration", "-600"), ("status", "x"),
    ("score", "high"), ("score", "nan"), ("score", "1e999"), ("score", ""),
    ("overlaps_window", "maybe"), ("location", "ZZ"), ("location", "asn/x"),
    ("datasource", ""), ("method", " "),
])
def test_refuses_an_ioda_value_that_does_not_parse(inputs, client, capsys, column, value):
    inputs.events[1] = network_event(**{column: value})
    refuse(inputs, client, capsys, f"events.csv line 3: {column} is ",
           secret=value if len(value) > 3 else None)


@pytest.mark.parametrize("column, value", [
    ("request_time_utc", "2001-01-01 00:00:01"), ("sha256_gz", "abc")])
def test_refuses_a_manifest_value_that_does_not_parse(inputs, client, capsys, column, value):
    inputs.manifest[1] = manifest_row(**{column: value})
    refuse(inputs, client, capsys, f"manifest.csv line 3: {column} is not ")


@pytest.mark.parametrize("column, value", [
    ("start_utc", "2001-03-01T10:00:00"), ("start_utc", "2001-02-30T10:00:00Z"),
    ("start_utc", ""), ("end_utc", "later"), ("asn", "AS64501"), ("asn", ""),
    ("uuid", "one"), ("uuid", ""), ("type", "CITY"),
])
def test_refuses_a_radar_value_that_does_not_parse(inputs, client, capsys, column, value):
    inputs.radar[0][1] = network_anomaly(2, **{column: value})
    refuse(inputs, client, capsys, f"radar0.csv line 3: {column} is ",
           secret=value if len(value) > 4 else None)


def test_refuses_a_retrieval_time_that_does_not_parse(inputs, client, capsys):
    inputs.retrieved[0] = "2001-02-03"
    refuse(inputs, client, capsys, "the time it was retrieved must be a UTC time")


def test_refuses_a_row_with_a_missing_field(inputs, client, capsys):
    del inputs.events[1]["duplicate_of"]
    refuse(inputs, client, capsys, "events.csv line 3: 12 fields, expected 13")


def test_refuses_an_empty_file(inputs, client, capsys):
    inputs.events = []
    refuse(inputs, client, capsys, "events.csv: has no rows")


def test_refuses_an_ioda_event_listed_twice(inputs, client, capsys):
    # The same event with another length is still the same event.
    inputs.events.append(event(duration="1200"))
    refuse(inputs, client, capsys, "events.csv line 4: location, datasource, method and start "
                                   "appear twice")


@pytest.mark.parametrize("file", [0, 1])
def test_refuses_a_radar_id_listed_twice(inputs, client, capsys, file):
    inputs.radar[file].append(network_anomaly(1))
    refuse(inputs, client, capsys, "uuid appears twice")


def test_refuses_a_raw_file_listed_twice_in_the_manifest(inputs, client, capsys):
    inputs.manifest.append(manifest_row(sha256_gz=SHA_B))
    refuse(inputs, client, capsys, "manifest.csv line 7: file appears twice")


def test_refuses_an_ioda_row_for_another_country(inputs, client, capsys):
    inputs.manifest[1] = manifest_row(url="https://ioda.example/?entityType=country&entityCode=YY")
    inputs.events[0] = event(location="country/YY")
    refuse(inputs, client, capsys, "events.csv line 2: location is another country")


@pytest.mark.parametrize("row", [anomaly(1, location_code="YY"),
                                 network_anomaly(1, location_code="YY")])
def test_refuses_a_radar_row_for_another_country(inputs, client, capsys, row):
    inputs.radar[0][0] = row
    refuse(inputs, client, capsys, "radar0.csv line 2: location_code is another country")


def test_refuses_a_radar_country_row_with_no_country(inputs, client, capsys):
    inputs.radar[0][0] = anomaly(1, location_code="")
    refuse(inputs, client, capsys, "radar0.csv line 2: location_code is empty")


def test_country_comes_from_the_command_line(inputs, client, capsys):
    inputs.country = "YY"
    refuse(inputs, client, capsys, "events.csv line 2: location is another country")


def test_refuses_an_event_whose_raw_file_is_not_in_the_manifest(inputs, client, capsys):
    inputs.manifest.remove(NETWORK_MANIFEST)
    refuse(inputs, client, capsys, "events.csv line 3: source_file is not in the manifest")


def test_refuses_an_event_from_a_file_requested_for_another_entity(inputs, client, capsys):
    inputs.events[1] = network_event(source_file=RAW_COUNTRY)
    refuse(inputs, client, capsys, "events.csv line 3: source_file was requested for another")


# --- IODA alerts ---

def alerts_with(inputs, line, row):
    """The default alerts, with the one on this line of the file replaced."""
    alerts = inputs.default_alerts()
    alerts[line - 2] = row
    return alerts


@pytest.mark.parametrize("column, value", [
    ("time", "yesterday"), ("time", ""), ("time", "1000000020.5"), ("time", "1000000020000"),
    ("value", "many"), ("value", "-41237"), ("value", "4.5"), ("value", ""),
    ("historyValue", "many"), ("historyValue", "4.5"), ("historyValue", ""),
    ("level", "warning"), ("level", "Critical"), ("level", ""),
    ("entity.type", "region"), ("entity.type", ""), ("entity.code", "x"), ("entity.code", "064500"),
    ("entity.name", ""), ("condition", ""), ("datasource", ""), ("method", " "),
    ("source_file", ""),
])
def test_refuses_an_alert_value_that_does_not_parse(inputs, client, capsys, column, value):
    inputs.alerts = alerts_with(inputs, 3, network_alert(**{column: value}))
    refuse(inputs, client, capsys, f"alerts.csv line 3: {column} is ",
           secret=value if len(value) > 3 else None)


def test_refuses_an_alert_listed_twice(inputs, client, capsys):
    # The same alert with another value and level is still the same alert.
    inputs.alerts = [*inputs.default_alerts(), alert(level="normal", value="1")]
    refuse(inputs, client, capsys, "alerts.csv line 5: entity.type, entity.code, datasource, "
                                   "method and time appear twice")


def test_refuses_an_alert_for_another_country(inputs, client, capsys):
    # The file and its request agree with each other, so only the country is wrong.
    inputs.manifest.append(manifest_row(
        url="https://ioda.example/alerts?entityType=country&entityCode=YY",
        file="country_YY__alerts.json.gz"))
    inputs.alerts = alerts_with(inputs, 4, recovery_alert(**{
        "entity.code": "YY", "source_file": "country_YY__alerts.json.gz"}))
    refuse(inputs, client, capsys, "alerts.csv line 4: entity.code is another country")


def test_refuses_an_alert_whose_raw_file_is_not_in_the_manifest(inputs, client, capsys):
    inputs.manifest.remove(NETWORK_ALERTS_MANIFEST)
    refuse(inputs, client, capsys, "alerts.csv line 3: source_file is not in the manifest")


def test_refuses_an_alert_from_a_file_requested_for_another_entity(inputs, client, capsys):
    inputs.alerts = alerts_with(inputs, 3, network_alert(source_file=ALERTS_COUNTRY))
    refuse(inputs, client, capsys, "alerts.csv line 3: source_file was requested for another")


NO_OPENING = "location, datasource, method and start have no alert that isn't normal"


@pytest.mark.parametrize("change", [
    {"level": "normal"}, {"time": "1000000080"}, {"datasource": "invented-b"},
    {"method": "other"},
])
def test_refuses_an_event_without_its_opening_alert(inputs, client, capsys, change):
    inputs.alerts = alerts_with(inputs, 2, alert(**change))
    refuse(inputs, client, capsys, f"events.csv line 2: {NO_OPENING}")


def test_an_alert_of_another_entity_opens_nothing(inputs, client, capsys):
    inputs.events = [event()]
    inputs.alerts = [network_alert()]  # same data source, method and time
    refuse(inputs, client, capsys, f"events.csv line 2: {NO_OPENING}")


def test_every_event_is_checked_for_its_opening_alert(inputs, client, capsys):
    inputs.alerts = [alert(), recovery_alert()]  # the second event's is missing
    refuse(inputs, client, capsys, f"events.csv line 3: {NO_OPENING}")


READER = SimpleNamespace(role="READER", entity_type="specialGroup", entity_id="projectReaders")


@pytest.mark.parametrize("changes, message", [
    ({"location": "EU"}, "exists in another location"),
    ({"access_entries": existing_dataset().access_entries + [READER]},
     "can be read by more than the project's owners"),
    ({"default_table_expiration_ms": 1000}, "deletes its tables after a set time"),
])
def test_refuses_an_unsafe_dataset(inputs, client, capsys, changes, message):
    client.dataset = existing_dataset(**changes)
    refuse(inputs, client, capsys, message)
    assert lor.main(inputs.argv("--dry-run")) == 1  # a dry run says so too


# --- BigQuery failures ---

def test_a_failed_load_is_reported_without_quoting_a_row(inputs, client, capsys):
    client.fail_on = "radar_anomalies"
    assert lor.main(inputs.argv()) == 2
    printed = "".join(capsys.readouterr())
    assert "FAILED while loading radar_anomalies" in printed
    assert "00000000-0000" not in printed


def test_a_short_table_is_a_failure(inputs, client, capsys):
    client.lose_rows = 1
    assert lor.main(inputs.argv()) == 2


# --- The dataset stays out of everything public ---

GUARDED = ("Bruin/assets", "streamlit", "llm_report_writer")


def files_naming_the_dataset(root):
    found = []
    for folder in GUARDED:
        assert (root / folder).is_dir(), f"{folder} is missing, so nothing was checked"
        for path in sorted((root / folder).rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts \
                    and lor.DATASET.encode() in path.read_bytes().lower():
                found.append(path.relative_to(root).as_posix())
    return found


def test_nothing_public_names_the_private_dataset():
    assert files_naming_the_dataset(ROOT) == []


@pytest.mark.parametrize("folder", GUARDED)
def test_the_guard_sees_a_mention(tmp_path, folder):
    for name in GUARDED:
        (tmp_path / name / "deep").mkdir(parents=True)
    assert files_naming_the_dataset(tmp_path) == []
    (tmp_path / folder / "deep" / "any.sql").write_text(
        "SELECT 1 FROM `proj.Outage_Records_Private.ioda_events`")
    assert files_naming_the_dataset(tmp_path) == [f"{folder}/deep/any.sql"]
