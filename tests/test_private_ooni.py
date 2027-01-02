"""The private build of the OONI tables (Bruin/scripts/private_build/private_ooni.py):
it writes to its own dataset only, and shows counts only.

Offline: a stand-in answers for BigQuery. Every value is invented.
"""

import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from google.api_core.exceptions import BadRequest, NotFound
from google.cloud.bigquery.table import Row

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "Bruin/scripts/private_build")]

import ooni_file_list  # noqa: E402
import private_ooni as po  # noqa: E402
from local_ingest_ooni import SCHEMA  # noqa: E402

DATASET = "my_private"
SECRET = "SECRET_RESULT"
GIB = 1024 ** 3
OWNERS = [("OWNER", "specialGroup", "projectOwners")]

def ooni(schema, *names):
    """Names in parts: the check-coverage page takes a full table name in a test for a
    test of that table's content, and these tests are about the build, not the tables."""
    return [f"{schema}.ooni_{name}" for name in names]


BASE, *_ = STAGING = ooni("stg", "measurements", "measurement_summary", "dns_observations",
                          "tcp_observations", "tls_observations", "http_observations")
GUARD, LOOKUP = ooni("int", "measurement_verdicts_confirmed_guard", "measurement_uid_band_lookup")
LISTED = {  # the tables the maintainer named
    *STAGING, GUARD, *ooni("int", "receive_time", "zero_accuracy_measurements",
                           "measurement_verdicts_candidate", "measurement_verdicts",
                           "experiment_results")}
EXTERNAL = BASE.split(".")[1]


def row(**columns):
    return Row(tuple(columns.values()), {name: n for n, name in enumerate(columns)})


class BigQuery:
    project = "p"

    def __init__(self):
        self.access = OWNERS
        self.jobs = []       # (sql, config) of what really ran
        self.loads = []
        self.bytes = 50 * 1024 ** 2
        self.stopped = {}    # part of a check's SQL: rows it stops
        self.spoil = None    # part of a query's SQL: what it gives instead
        self.created = None

    def get_dataset(self, name):
        assert name == f"p.{DATASET}"
        if self.access is None:
            raise NotFound(name)
        return SimpleNamespace(access_entries=[
            SimpleNamespace(role=role, entity_type=kind, entity_id=who)
            for role, kind, who in self.access])

    def create_dataset(self, dataset):
        self.created = dataset
        self.access = [(e.role, e.entity_type, e.entity_id) for e in dataset.access_entries]

    def get_table(self, name):
        assert name == f"p.{DATASET}.ooni_measurements"
        return SimpleNamespace(external_data_configuration=SimpleNamespace(
            source_uris=[f"gs://b/{JULY['object']}"]))

    def load_table_from_file(self, handle, name, job_config):
        self.loads.append((name, handle.read(), job_config))
        return SimpleNamespace(result=lambda: None, job_id="load1")

    def query(self, sql, job_config):
        if job_config.dry_run:
            return SimpleNamespace(total_bytes_processed=self.bytes, referenced_tables=["t"])
        self.jobs.append((sql, job_config))
        answer = self.answer(sql)

        def result():
            if isinstance(answer, Exception):
                raise answer
            return iter(answer)
        return SimpleNamespace(result=result, job_id="job1", total_bytes_billed=self.bytes)

    def answer(self, sql):
        if self.spoil and self.spoil[0] in sql:
            return self.spoil[1]
        if "AS month, COUNT(*) AS n" in sql:
            return [row(test_name="tor", test_version="0.4.0", month="2025-07", n=12)]
        if re.match(r"SELECT (\(|COUNT)", sql):
            return [row(n=next((n for part, n in self.stopped.items() if part in sql), 0))]
        # A build's own answer. Nothing may read it.
        return [row(ooni_verdict=SECRET, failure=SECRET)]


JULY = {"first_day": "2025-07-01", "last_day": "2025-07-31",
        "object": ooni_file_list.object_name("b" * 64), "bytes": 1_563_052_677,
        "md5": "B" * 22 + "==", "rows": 5, "sha256": "b" * 64, "manifest": "july.manifest.json"}


@pytest.fixture
def bq(monkeypatch, tmp_path):
    fake = BigQuery()
    listed = json.loads(ooni_file_list.FILE_LIST.read_text())[:1] + [JULY]
    (tmp_path / "ooni_files.json").write_text(json.dumps(listed))
    monkeypatch.setattr(ooni_file_list, "FILE_LIST", tmp_path / "ooni_files.json")
    monkeypatch.setattr(po, "make_client", lambda project: fake)
    monkeypatch.setattr(po, "project_roles", lambda project: [])
    return fake


def build(*options):
    return po.main(["build", "--dataset", DATASET, "--project-id", "p", *options])


# ---------------------------------------------------------------------------
# WHICH TABLES, AND WHERE THEY GO
# ---------------------------------------------------------------------------
def test_the_tables_come_from_depends_and_each_follows_what_it_reads():
    assets = po.read_assets()
    order = po.build_order(assets)
    assert set(order) == LISTED and len(order) == len(LISTED)
    for n, name in enumerate(order):
        assert not set(assets[name].depends) & set(order[n:])


def test_every_table_is_built_in_the_private_dataset_from_private_tables(bq):
    assert build("--max-gib", "100") == 0
    written = {config.destination.table_id for _, config in bq.jobs if config.destination}
    assert written == {name.replace(".", "_") for name in LISTED - {GUARD}}
    project = po.variables()["project_id"]
    for sql, config in bq.jobs:
        if config.destination:
            assert (config.destination.project, config.destination.dataset_id) == ("p", DATASET)
            assert config.write_disposition == "WRITE_TRUNCATE"
        assert "{{" not in sql
        named = set(re.findall(rf"`{project}\.(\w+\.\w+)`", sql))
        assert not named & LISTED, "a live OONI table is read"
        assert f"civil_liberties_staging.{EXTERNAL}`" not in sql


def test_the_sql_is_the_assets_own(bq):
    build("--max-gib", "100")
    values = po.variables()
    for name in LISTED:
        own = po.fill_in(po.read_assets()[name].sql, {**values, "end_date": "2025-07-31"})
        back = [sql.replace(f"{DATASET}.stg_ooni", "stg.ooni").replace(f"{DATASET}.int_ooni", "int.ooni")
                .replace(f"{DATASET}.{EXTERNAL}", f"civil_liberties_staging.{EXTERNAL}")
                for sql, _ in bq.jobs]
        assert own in back, name


def test_partitions_and_clusters_are_those_of_the_header(bq):
    build("--max-gib", "100")
    config = next(c for _, c in bq.jobs if c.destination
                  and c.destination.table_id == BASE.replace(".", "_"))
    assert config.time_partitioning.field == "measurement_date"
    assert config.clustering_fields == ["country", "test_name"]


def test_the_months_checked_are_those_of_the_files(bq):
    build("--max-gib", "100")
    sql = next(sql for sql, _ in bq.jobs if "expected_month" in sql)
    assert "DATE '2025-07-01'" in sql and "DATE '2025-07-31'" in sql


def test_own_copy_builds_a_reference_table_from_the_repository(bq):
    assert build("--max-gib", "100", "--own-copy", LOOKUP, "--own-copy", po.VERSIONS) == 0
    (name, data, config), = bq.loads
    assert name == f"p.{DATASET}.{LOOKUP.replace('.', '_')}"
    assert data == (ROOT / f"Bruin/assets/reference/{LOOKUP.split('.')[1]}.csv").read_bytes()
    assert [field.name for field in config.schema] == data.decode().splitlines()[0].split(",")
    assert any(f"{DATASET}.{LOOKUP.replace('.', '_')}`" in sql for sql, _ in bq.jobs)
    assert not any(f"{po.VERSIONS}`" in sql for sql, _ in bq.jobs)


def test_own_copy_of_something_else_stops(bq, capsys):
    assert build("--dry-run", "--own-copy", BASE) == 1
    assert "isn't a reference table" in capsys.readouterr().err


@pytest.mark.parametrize("sql, message", [
    ("SELECT * FROM `{{ var.project_id }}.marts.dim_other`", "isn't in its depends"),
    (f"SELECT * FROM {BASE}", "without backticks"),
    ("SELECT '{{ var.other }}'", "no variable other"),
    ("{% if x %}SELECT 1{% endif %}", "template")])
def test_sql_that_could_read_something_unexpected_stops(sql, message):
    asset = po.Asset("int.x", Path("x.sql"), {}, sql, [BASE])
    with pytest.raises(po.Stop, match=message):
        po.point_to(sql, asset, po.variables(), DATASET, {BASE})


def test_functions_and_reference_tables_stay_live():
    sql = "SELECT `{{ var.project_id }}.stg.f`(x) FROM `{{ var.project_id }}.marts.dim_y`"
    asset = po.Asset("int.x", Path("x.sql"), {}, sql, ["stg.udf_f", "marts.dim_y"])
    assert po.point_to(sql, asset, po.variables(), DATASET, set()) == po.fill_in(sql, po.variables())


# ---------------------------------------------------------------------------
# THE DATASET
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("name", [
    "stg", "int", "marts", "INT", "civil_liberties_staging", "raw", "reporting",
    "outage_records_private", "x", "a-b", "a.b"])
def test_a_dataset_of_the_pipeline_or_a_bad_name_is_refused(bq, capsys, name):
    assert po.main(["build", "--dataset", name, "--project-id", "p", "--max-gib", "100"]) == 1
    assert bq.jobs == []


@pytest.mark.parametrize("entry", [
    ("READER", "specialGroup", "allAuthenticatedUsers"), ("READER", "iamMember", "allUsers"),
    ("READER", "userByEmail", "bruin-ci@p.iam.gserviceaccount.com"),
    ("READER", "userByEmail", "clio-streamlit-dashboard@p.iam.gserviceaccount.com"),
    ("READER", "specialGroup", "projectReaders"), ("READER", "domain", "example.org"),
    (None, "view", "some_view")])
def test_a_dataset_that_someone_else_can_read_is_refused(bq, capsys, entry):
    bq.access = [*OWNERS, entry]
    assert build("--max-gib", "100") == 1
    assert "more than the project's owners" in capsys.readouterr().err
    assert bq.jobs == []


@pytest.mark.parametrize("role, member, refused", [
    ("roles/viewer", "serviceAccount:bruin-ci@p.iam.gserviceaccount.com", True),
    ("roles/bigquery.dataViewer",
     "serviceAccount:clio-streamlit-dashboard@p.iam.gserviceaccount.com", True),
    ("roles/bigquery.dataViewer", "allUsers", True),
    ("roles/bigquery.dataViewer", "allAuthenticatedUsers", True),
    ("roles/bigquery.jobUser", "serviceAccount:bruin-ci@p.iam.gserviceaccount.com", False),
    ("roles/owner", "user:someone@example.org", False)])
def test_a_role_on_the_whole_project_counts_too(bq, monkeypatch, role, member, refused):
    monkeypatch.setattr(po, "project_roles", lambda project: [{"role": role, "members": [member]}])
    assert build("--dry-run") == (1 if refused else 0)


def test_create_gives_the_owners_only_and_a_missing_dataset_stops(bq, capsys):
    bq.access = None
    assert build("--dry-run") == 1
    assert "doesn't exist" in capsys.readouterr().err
    assert po.main(["create", "--dataset", DATASET, "--project-id", "p"]) == 0
    assert bq.access == OWNERS
    assert bq.created.location == "us-central1"


def test_the_external_table_may_only_read_listed_files(bq, monkeypatch, capsys):
    monkeypatch.setattr(bq, "get_table", lambda name: SimpleNamespace(
        external_data_configuration=SimpleNamespace(source_uris=["gs://b/staging/other.parquet"])))
    assert build("--dry-run") == 1
    assert "isn't in the list of files" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# COUNTS ONLY
# ---------------------------------------------------------------------------
def test_the_build_shows_counts_and_nothing_else(bq, capsys, caplog):
    bq.stopped = {"test_name IN ('web_connectivity', 'facebook_messenger')": 323}
    assert build("--max-gib", "100") == 1
    shown = capsys.readouterr()
    assert re.search(r"tor +0\.4\.0 +2025-07 +12", shown.out)
    assert re.search(r"323  stg\.\w+_summary: web_connectivity_and", shown.out)
    assert "checks that would stop a rebuild: 1" in shown.out
    assert SECRET not in shown.out + shown.err + caplog.text


ROWS, ONE_CHECK = "AS month, COUNT(*) AS n", "COUNTIF(date_rule_state IS NULL)"
GOOD = {"test_name": "tor", "test_version": "0.4.0", "month": "2025-07", "n": 1}


@pytest.mark.parametrize("where, answer", [
    # A verdict, a failure or a whole row beside the counts, or in their place.
    (ROWS, [row(**GOOD, ooni_verdict=SECRET)]),
    (ROWS, [row(**GOOD, failure=SECRET), row(**GOOD)]),
    (ROWS, [row(measurement_id=SECRET, result_state=SECRET)]),
    (ROWS, [row(**{**GOOD, "n": SECRET})]),
    (ONE_CHECK, [row(n=0, failure=SECRET)]),
    (ONE_CHECK, [row(failure=SECRET)]),
    (ONE_CHECK, [row(n=SECRET)]),
    # BigQuery's own message can quote a value.
    (ONE_CHECK, BadRequest(f"Bad value: {SECRET}")),
    (ROWS, ValueError(SECRET)),
    ("SELECT ERROR(", BadRequest(f"row(s) with {SECRET}")),
    ("CREATE", None),
])
def test_forbidden_columns_reach_neither_screen_nor_log_nor_error(bq, capsys, caplog, where, answer):
    caplog.set_level("DEBUG")
    if answer is None:
        # A failure before the job exists, in a place nobody thought of.
        bq.load_table_from_file = lambda *a, **k: (_ for _ in ()).throw(KeyError(SECRET))
        code = build("--max-gib", "100", "--own-copy", LOOKUP)
    else:
        bq.spoil = (where, answer)
        code = build("--max-gib", "100")
    assert code in (1, 2)
    shown = capsys.readouterr()
    assert shown.err.startswith(("STOPPED.", "FAILED"))
    assert SECRET not in shown.out + shown.err + caplog.text


@pytest.mark.parametrize("n", [SECRET, None, True, 0.5, -1])
def test_only_a_count_is_taken_for_a_count(n):
    with pytest.raises(po.Stop, match="something else than a count"):
        po.counts([row(n=n)])


@pytest.mark.parametrize("column, value", [
    ("test_name", SECRET),("test_name", "dns failure: x"), ("test_version", SECRET),
    ("test_version", None), ("month", SECRET)])
def test_text_that_does_not_look_right_is_hidden_but_counted(bq, capsys, column, value):
    bq.spoil = (ROWS, [row(**{**GOOD, column: value, "n": 41}), row(**{**GOOD, column: value})])
    assert build("--max-gib", "100") == 0
    shown = capsys.readouterr()
    assert re.search(r"\(not shown\).* 42\n", shown.out)
    assert SECRET not in shown.out + shown.err


def test_the_error_names_the_step_and_the_job(bq, capsys):
    bq.spoil = ("SELECT ERROR(", BadRequest(SECRET))
    build("--max-gib", "100")
    assert capsys.readouterr().err == (
        f"STOPPED. run {GUARD} failed: BadRequest, job job1\n")


# ---------------------------------------------------------------------------
# THE PRICE
# ---------------------------------------------------------------------------
def test_dry_run_shows_each_step_and_builds_nothing(bq, capsys):
    assert build("--dry-run") == 0
    out = capsys.readouterr().out
    # A tenth of the size of the file in use, so a tenth of 61.5 GiB.
    assert re.search(rf"6\.150 GiB  build {re.escape(BASE)}\n", out)
    assert all(f"  {'run' if 'guard' in name else 'build'} {name}\n" in out for name in LISTED)
    assert "nothing was built" in out
    assert bq.jobs == []


def test_no_cap_or_a_cap_below_the_estimate_builds_nothing(bq, capsys):
    assert build() == 1
    assert "Give the cap" in capsys.readouterr().err
    assert build("--max-gib", "6") == 1
    assert "over the cap" in capsys.readouterr().err
    assert bq.jobs == []


def test_the_cap_holds_during_the_build_too(bq, capsys):
    step = bq.query

    def dearer(sql, job_config):
        # On the private tables, the price turns out to be far higher than planned.
        if job_config.dry_run and f"{DATASET}." in sql:
            return SimpleNamespace(total_bytes_processed=60 * GIB, referenced_tables=["t"])
        return step(sql, job_config)
    bq.query = dearer
    assert build("--max-gib", "20") == 1
    assert "what is left of the cap" in capsys.readouterr().err
    assert len(bq.jobs) == 1  # the base table, which BigQuery's own limit guards
    assert bq.jobs[0][1].maximum_bytes_billed == 20 * GIB


def test_each_job_gets_what_is_left_of_the_cap(bq):
    build("--max-gib", "20")
    limits = [config.maximum_bytes_billed for _, config in bq.jobs]
    assert limits == [20 * GIB - n * bq.bytes for n in range(len(limits))]


# ---------------------------------------------------------------------------
# THE CHECKS
# ---------------------------------------------------------------------------
def test_every_check_of_the_headers_is_counted():
    for name in LISTED:
        header = po.read_assets()[name].header
        expected = sum(len(c.get("checks") or []) for c in header.get("columns") or [])
        expected += len(header.get("custom_checks") or [])
        assert len(po.check_queries(po.read_assets()[name])) == expected


def test_a_check_that_cannot_be_counted_stops():
    for header in ({"columns": [{"name": "a", "checks": [{"name": "pattern"}]}]},
                   {"custom_checks": [{"name": "a", "query": "SELECT 1", "value": 1}]}):
        with pytest.raises(po.Stop):
            po.check_queries(po.Asset("int.x", Path("x.sql"), header))


def test_checks_count_the_rows_they_stop():
    from bigquery_on_duckdb import connect, need_duckdb_and_sqlglot, to_duckdb
    need_duckdb_and_sqlglot()
    con = connect()
    con.execute("CREATE TABLE int_x AS FROM (VALUES ('a'), ('a'), ('b'), (NULL), ('c'), ('a')) AS t(k)")
    header = {
        "columns": [{"name": "k", "checks": [
            {"name": "not_null"}, {"name": "unique"}, {"name": "accepted_values", "value": ["a", "b"]}]}],
        "custom_checks": [{"name": "own", "value": 0, "query":
                           "WITH q AS (SELECT k FROM `{{ var.project_id }}.int.x`)\n"
                           "SELECT COUNTIF(k = 'a') FROM q;\n"}]}
    found = {check: con.execute(to_duckdb(sql)).fetchone()[0]
             for check, sql in po.check_queries(po.Asset("int.x", Path("x"), header)).items()}
    assert found == {"k: not_null": 1, "k: unique": 2, "k: accepted_values": 1, "own": 3}


# ---------------------------------------------------------------------------
# A LOOK AT A NEW FILE
# ---------------------------------------------------------------------------
def test_known_versions_are_the_rows_of_the_version_table():
    from bigquery_on_duckdb import body, connect, need_duckdb_and_sqlglot, to_duckdb
    need_duckdb_and_sqlglot()
    rows = connect().execute(to_duckdb(
        body("marts/dims/dim_ooni_probe_version_accuracy.sql"))).fetchall()
    found = {tuple(r[0].values())[:2] if isinstance(r[0], dict) else r[:2] for r in rows}
    assert po.known_versions() == found
    assert len({test for test, _ in found}) == 6


def test_look_counts_what_has_to_be_reviewed(tmp_path, capsys):
    hour = datetime(2025, 7, 10, 11, tzinfo=timezone.utc)
    known = sorted(po.known_versions())

    def measurement(test, version, started=hour, report_id="R"):
        return {"measurement_id": SECRET, "report_id": report_id, "input": SECRET,
                "test_name": test, "test_version": version, "failure": SECRET,
                "raw_test_keys": SECRET, "raw_measurement": SECRET,
                "measurement_start_time": started, "measurement_date": started.date(),
                "source_file": f"11\\XX\\x\\{hour:%Y%m%d%H}_XX_x.n0.0.jsonl.gz"}

    def look(*rows, last_day="2025-07-31"):
        pq.write_table(pa.Table.from_pylist(list(rows), schema=SCHEMA), tmp_path / "new.parquet")
        (tmp_path / "new.manifest.json").write_text(
            json.dumps({"start_date": "2025-07-01", "end_date": last_day}))
        code = po.main(["look", str(tmp_path / "new.parquet")])
        shown = capsys.readouterr()
        assert SECRET not in shown.out + shown.err
        return code, shown.out

    every_test = [measurement(*{test: (test, version) for test, version in known}[test])
                  for test in {test for test, _ in known}]
    code, out = look(*every_test)
    assert code == 0, out

    code, out = look(
        *every_test, measurement("tor", "9.9.9"), measurement("facebook_messenger", "0.2.1"),
        measurement(SECRET, "1"), measurement("tor", "0.4.0", hour + timedelta(minutes=90)),
        measurement("tor", "0.4.0", hour + timedelta(minutes=90), report_id=None),
        last_day="2025-08-31")
    assert code == 1
    assert "tor 9.9.9: 1 row(s)" in out
    assert "facebook_messenger: 1 row(s)" in out and "(not shown): 1 row(s)" in out
    assert "months without rows, for the tests CLIO knows: 6" in out and "tor 2025-08\n" in out
    assert "aren't in it: 2" in out


def test_look_needs_the_manifest(tmp_path, capsys):
    assert po.main(["look", str(tmp_path / "new.parquet")]) == 1
    assert "doesn't exist" in capsys.readouterr().err


def test_months():
    from datetime import date
    assert po.months(date(2025, 11, 3), date(2026, 2, 1)) == ["2025-11", "2025-12", "2026-01", "2026-02"]
