"""The OONI load step attaches the files in the list, only complete ones, and never
overwrites one (TD-191).

Offline: Google's clients are replaced by fakes, so there is no network call and
no sign-in. Covers Bruin/assets/load/ooni_to_gcs.py.
"""

import base64
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from google.api_core.exceptions import NotFound

ROOT = Path(__file__).resolve().parents[1]
ASSET = ROOT / "Bruin/assets/load/ooni_to_gcs.py"
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "Bruin/scripts/private_build")]

import ooni_file_list  # noqa: E402
import private_ooni  # noqa: E402

BUCKET = "gs://civil-liberties-data/"
OLD = "staging/ooni/ooni_measurements.parquet"
OLD_ROWS = 7
LIVE = "p.civil_liberties_staging.ooni_measurements"
PRIVATE = "p.my_private.ooni_measurements"


class FakeCloud:
    """Records what the asset does, in order."""

    project = "p"

    def __init__(self):
        self.log = []
        self.objects = {OLD: SimpleNamespace(size=100, md5_hash="A" * 22 + "==")}
        self.rows_of = {BUCKET + OLD: OLD_ROWS}
        self.tables = {LIVE: [BUCKET + OLD]}
        self.lost_rows = 0
        self.count_error = None

    # storage
    def bucket(self, name):
        assert name == "civil-liberties-data"
        return self

    def get_blob(self, name):
        return self.objects.get(name)

    def blob(self, name):
        def upload(path, if_generation_match=None, checksum=None):
            assert if_generation_match == 0
            data = Path(path).read_bytes()
            self.log.append(("upload", name))
            self.rows_of[BUCKET + name] = pq.read_metadata(path).num_rows
            self.objects[name] = SimpleNamespace(
                size=len(data),
                md5_hash=base64.b64encode(hashlib.md5(data).digest()).decode())
        return SimpleNamespace(upload_from_filename=upload)

    # bigquery
    def get_table(self, ref):
        if ref not in self.tables:
            raise NotFound(ref)
        return SimpleNamespace(
            external_data_configuration=SimpleNamespace(source_uris=self.tables[ref]))

    def query(self, sql, job_config=None):
        self.log.append(("query", sql))
        table = sql.split("`")[1]
        if sql.startswith("SELECT COUNT(*)"):
            if self.count_error:
                raise self.count_error
            n = sum(self.rows_of[uri] for uri in self.tables[table]) - self.lost_rows
            return SimpleNamespace(result=lambda: [SimpleNamespace(n=n)])
        assert sql.startswith("CREATE OR REPLACE EXTERNAL TABLE")
        self.tables[table] = sql.split("'")[3::2]
        return SimpleNamespace(result=lambda: [])


@pytest.fixture
def asset(monkeypatch):
    # The local tooling environment may lack google-cloud-storage; a fake does here.
    try:
        import google.cloud.storage  # noqa: F401
    except ImportError:
        monkeypatch.setitem(
            sys.modules, "google.cloud.storage", types.ModuleType("google.cloud.storage"))
    spec = importlib.util.spec_from_file_location("ooni_to_gcs_under_test", ASSET)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def cloud(asset, monkeypatch, tmp_path):
    """The file in use, and a new local file for July 2025 that is listed and released."""
    fake = FakeCloud()
    monkeypatch.setattr(asset, "storage", SimpleNamespace(Client=lambda project: fake))
    monkeypatch.setattr(asset, "bigquery", SimpleNamespace(
        Client=lambda project: fake, QueryJobConfig=lambda **options: options))
    monkeypatch.setattr(asset, "LOCAL_DIR", tmp_path)
    monkeypatch.setattr(asset, "PROJECT_ID", "p")
    monkeypatch.setattr(ooni_file_list, "FILE_LIST", tmp_path / "ooni_files.json")
    monkeypatch.setattr(private_ooni, "check_private_dataset",
                        lambda client, dataset: fake.log.append(("access", dataset)))
    monkeypatch.setenv("TARGET_ENV", "staging")
    monkeypatch.setenv("OONI_LOAD_TARGET", "live")

    pq.write_table(pa.table({"measurement_id": ["a", "b", "c"]}), july(asset))
    write_manifest(asset)
    write_list(OLD_ENTRY, {**asset.describe(july(asset)), "released": True})
    return fake


OLD_ENTRY = {
    "first_day": "2023-06-01", "last_day": "2025-06-30", "object": OLD, "bytes": 100,
    "md5": "A" * 22 + "==", "rows": OLD_ROWS, "sha256": None, "manifest": None,
    "released": True,
}


def july(asset):
    return asset.LOCAL_DIR / "july.parquet"


def write_manifest(asset, **changes):
    data = july(asset).read_bytes()
    (asset.LOCAL_DIR / "july.manifest.json").write_text(json.dumps({
        "parquet_sha256": hashlib.sha256(data).hexdigest(),
        "parquet_bytes": len(data),
        "parquet_rows": 3,
        "bad_files": [],
        "start_date": "2025-07-01",
        "end_date": "2025-07-31",
        **changes,
    }))


def write_list(*entries):
    ooni_file_list.FILE_LIST.write_text(json.dumps(entries))


def read_list():
    return json.loads(ooni_file_list.FILE_LIST.read_text())


def switch_to(table, *names):
    listed = ", ".join(f"'{BUCKET}{name}'" for name in names)
    return (f"CREATE OR REPLACE EXTERNAL TABLE `{table}`\n"
            f"OPTIONS (format = 'PARQUET', uris = [{listed}])")


def count_of(table):
    return f"SELECT COUNT(*) AS n FROM `{table}`"


def nothing_changed(cloud):
    return [entry for entry in cloud.log if entry[0] != "access"] == []


# ---------------------------------------------------------------------------
# LIVE
# ---------------------------------------------------------------------------
def test_todays_list_attaches_the_same_single_file(asset, cloud):
    for file in asset.LOCAL_DIR.glob("july.*"):
        file.unlink()
    write_list(OLD_ENTRY)

    result = asset.materialize()

    assert cloud.log == [("query", switch_to(LIVE, OLD)), ("query", count_of(LIVE))]
    assert result["gcs_object"].tolist() == [OLD]
    assert result["row_count"].tolist() == [OLD_ROWS]


def test_a_new_file_is_uploaded_and_stands_beside_the_old_one(asset, cloud, capsys):
    result = asset.materialize()

    name = read_list()[1]["object"]
    assert cloud.log == [
        ("upload", name), ("query", switch_to(LIVE, OLD, name)), ("query", count_of(LIVE))]
    assert name == ooni_file_list.object_name(
        hashlib.sha256(july(asset).read_bytes()).hexdigest()) != OLD
    assert result["row_count"].tolist() == [OLD_ROWS, 3]
    assert f"TARGET: live ({LIVE}), 2 file(s)" in capsys.readouterr().out


def test_live_refuses_a_file_that_is_not_released(asset, cloud):
    old, new = read_list()
    write_list(old, {**new, "released": False})
    with pytest.raises(RuntimeError, match=f"not released.*{new['object']}"):
        asset.materialize()
    assert nothing_changed(cloud)


@pytest.mark.parametrize("changes, message", [
    ({"first_day": "2025-06-30"}, "overlap"), ({"first_day": "2025-07-02"}, "gap")])
def test_overlap_and_gap_stop_before_anything_else(asset, cloud, changes, message):
    old, new = read_list()
    write_list(old, {**new, **changes})
    with pytest.raises(RuntimeError, match=message):
        asset.materialize()
    assert nothing_changed(cloud)


def test_a_missing_object_stops_the_switch(asset, cloud):
    del cloud.objects[OLD]
    with pytest.raises(RuntimeError, match=f"{OLD} is missing"):
        asset.materialize()
    assert nothing_changed(cloud)


@pytest.mark.parametrize("field, value", [("size", 99), ("md5_hash", "B" * 22 + "==")])
def test_an_object_with_another_size_or_md5_stops_the_switch(asset, cloud, field, value):
    setattr(cloud.objects[OLD], field, value)
    with pytest.raises(RuntimeError, match="exists with other contents"):
        asset.materialize()
    assert nothing_changed(cloud)


def test_a_new_file_that_is_not_in_the_list_stops(asset, cloud):
    write_list(OLD_ENTRY)
    with pytest.raises(RuntimeError, match="july.manifest.json describes isn't in the list"):
        asset.materialize()
    assert nothing_changed(cloud)


def test_missing_parquet_or_manifest(asset, cloud):
    parquet, manifest = july(asset), asset.LOCAL_DIR / "july.manifest.json"
    manifest.unlink()
    with pytest.raises(FileNotFoundError, match="Missing manifest"):
        asset.materialize()
    parquet.unlink()
    with pytest.raises(FileNotFoundError, match="no local file to upload"):
        asset.materialize()
    assert nothing_changed(cloud)


def test_changed_parquet(asset, cloud):
    data = bytearray(july(asset).read_bytes())
    data[10] ^= 0xFF    # same size, other contents
    july(asset).write_bytes(data)
    with pytest.raises(RuntimeError, match="parquet_sha256"):
        asset.materialize()
    assert nothing_changed(cloud)


@pytest.mark.parametrize("changes, message", [
    ({"parquet_bytes": 1}, "parquet_bytes"),
    ({"parquet_rows": 4}, "parquet_rows: file 3, manifest 4"),
    ({"bad_files": [{"file": r"11\KE\tor\bad.jsonl.gz", "reason": "cut short"}]},
     "bad.jsonl.gz: cut short"),
    ({"end_date": "2025-07-30"}, "last_day: file 2025-07-30, list 2025-07-31"),
])
def test_manifest_that_does_not_fit(asset, cloud, changes, message):
    write_manifest(asset, **changes)
    with pytest.raises(RuntimeError, match=message):
        asset.materialize()
    assert nothing_changed(cloud)


@pytest.mark.parametrize("field, value", [("rows", 4), ("bytes", 5), ("md5", "C" * 22 + "==")])
def test_a_local_file_that_is_not_the_listed_one(asset, cloud, field, value):
    old, new = read_list()
    write_list(old, {**new, field: value})
    with pytest.raises(RuntimeError, match=f"{field}: file .*, list"):
        asset.materialize()
    assert nothing_changed(cloud)


@pytest.mark.parametrize("text, message", [
    ("{", "isn't readable JSON"), ('{"bad_files": []}', "has no end_date, parquet_bytes")])
def test_unusable_manifest(asset, cloud, text, message):
    (asset.LOCAL_DIR / "july.manifest.json").write_text(text)
    with pytest.raises(RuntimeError, match=message):
        asset.materialize()
    assert nothing_changed(cloud)


def test_other_row_count_after_the_switch_gives_the_way_back(asset, cloud):
    cloud.lost_rows = 1
    with pytest.raises(RuntimeError) as error:
        asset.materialize()
    assert "has 9 rows" in str(error.value) and "the list says 10" in str(error.value)
    assert switch_to(LIVE, OLD) in str(error.value)


def test_failed_count_gives_the_way_back(asset, cloud):
    cloud.count_error = ValueError("not a Parquet file")
    with pytest.raises(RuntimeError) as error:
        asset.materialize()
    assert switch_to(LIVE, OLD) in str(error.value)


def test_first_load_has_no_way_back(asset, cloud):
    cloud.tables, cloud.lost_rows = {}, 1
    with pytest.raises(RuntimeError, match="no earlier file"):
        asset.materialize()


def test_second_run_uploads_nothing(asset, cloud):
    asset.materialize()
    cloud.log.clear()
    assert asset.materialize()["row_count"].sum() == OLD_ROWS + 3
    assert [kind for kind, _ in cloud.log] == ["query", "query"]


# ---------------------------------------------------------------------------
# THE TARGET IS SAID, NEVER GUESSED
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("value, message", [
    (None, "not set"), ("", "not set"), ("dev", "dev"),
    ("prod", "not supported"), (" PROD ", "not supported")])
def test_target_env_has_to_be_staging(asset, cloud, monkeypatch, value, message):
    # The command line used to be searched for the word; now it isn't read at all.
    monkeypatch.setattr(sys, "argv", ["run", "/home/me/staging/x", "--env=prod"])
    if value is None:
        monkeypatch.delenv("TARGET_ENV")
    else:
        monkeypatch.setenv("TARGET_ENV", value)
    with pytest.raises(RuntimeError, match=message):
        asset.materialize()
    assert nothing_changed(cloud)


@pytest.mark.parametrize("value, message", [
    (None, "not set"), ("", "not set"), ("staging", "staging"),
    ("private", "can't be used in a Bruin run")])
def test_a_bruin_run_has_to_say_live(asset, cloud, monkeypatch, value, message):
    if value is None:
        monkeypatch.delenv("OONI_LOAD_TARGET")
    else:
        monkeypatch.setenv("OONI_LOAD_TARGET", value)
    with pytest.raises(RuntimeError, match=message):
        asset.materialize()
    assert nothing_changed(cloud)


@pytest.mark.parametrize("line", [[], ["--target", "live"], ["--target", "other"],
                                  ["--target", "private"], ["--dataset", "my_private"]])
def test_the_command_line_needs_a_target_and_never_loads_live(asset, cloud, line):
    with pytest.raises(SystemExit) as error:
        asset.main(line)
    assert error.value.code == 2
    assert nothing_changed(cloud)


# ---------------------------------------------------------------------------
# PRIVATE
# ---------------------------------------------------------------------------
def private(asset, *names, dataset="my_private"):
    asset.main(["--target", "private", "--dataset", dataset, "--local-dir", str(asset.LOCAL_DIR),
                *(part for name in names for part in ("--file", name))])


def test_private_attaches_only_the_named_file_and_leaves_live_alone(asset, cloud, capsys):
    old, new = read_list()
    write_list(old, {**new, "released": False})
    private(asset, Path(new["object"]).name)
    assert cloud.log == [
        ("access", "my_private"), ("upload", new["object"]),
        ("query", switch_to(PRIVATE, new["object"])), ("query", count_of(PRIVATE))]
    assert cloud.tables[LIVE] == [BUCKET + OLD]
    assert f"TARGET: private ({PRIVATE}), 1 file(s)" in capsys.readouterr().out


def test_private_needs_names_that_are_in_the_list(asset, cloud):
    with pytest.raises(SystemExit, match="Name the files"):
        private(asset)
    with pytest.raises(SystemExit, match="Not in the list of files: other.parquet"):
        private(asset, "other.parquet")
    assert cloud.log == []


def test_private_files_have_to_follow_each_other_too(asset, cloud):
    old, new = read_list()
    august = {**new, "first_day": "2025-08-01", "last_day": "2025-08-31",
              "sha256": "c" * 64, "object": ooni_file_list.object_name("c" * 64)}
    write_list(old, new, august)
    with pytest.raises(SystemExit, match="gap"):
        private(asset, OLD, august["object"])
    assert nothing_changed(cloud)


def test_private_stops_if_the_dataset_is_refused(asset, cloud, monkeypatch):
    def refuse(client, dataset):
        raise private_ooni.Stop("others can read it")
    monkeypatch.setattr(private_ooni, "check_private_dataset", refuse)
    with pytest.raises(SystemExit, match="others can read it"):
        private(asset, read_list()[1]["object"])
    assert cloud.log == []


# ---------------------------------------------------------------------------
def test_describe_prints_an_entry_that_is_valid_and_not_released(asset, cloud, capsys):
    asset.main(["--describe", str(july(asset))])
    entry = json.loads(capsys.readouterr().out)
    assert entry["released"] is False
    assert (entry["first_day"], entry["last_day"], entry["rows"]) == ("2025-07-01", "2025-07-31", 3)
    write_list(OLD_ENTRY, entry)
    assert len(ooni_file_list.read_file_list()) == 2
    assert cloud.log == []


def test_the_asset_imports_as_bruin_does_it():
    """The repo root on the path, the asset by its module name, and no scripts/."""
    code = (f"import sys, importlib; sys.path.insert(0, {str(ROOT)!r}); "
            "m = importlib.import_module('Bruin.assets.load.ooni_to_gcs'); "
            "print(m.read_file_list.__module__, 'yaml' in sys.modules)")
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    done = subprocess.run([sys.executable, "-c", code], cwd="/", env=env,
                          capture_output=True, text=True)
    # PyYAML isn't in Bruin/requirements.txt, so a Bruin run must not need it.
    assert done.stdout.split() == ["ooni_file_list", "False"], done.stderr


def test_nothing_is_deleted():
    code = ASSET.read_text()
    assert "delete" not in code.split("@bruin\"\"\"")[1].lower()
