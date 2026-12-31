"""The OONI load step loads only a complete file, and never overwrites one (TD-191).

Offline: Google's clients are replaced by fakes, so there is no network call and
no sign-in. Covers Bruin/assets/load/ooni_to_gcs.py.
"""

import base64
import hashlib
import importlib.util
import json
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
OLD_URI = "gs://civil-liberties-data/staging/ooni/ooni_measurements.parquet"


class FakeCloud:
    """Records what the asset does, in order."""

    def __init__(self):
        self.log = []
        self.objects = {}
        self.uris = [OLD_URI]
        self.rows = 3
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
            self.objects[name] = SimpleNamespace(
                size=len(data),
                md5_hash=base64.b64encode(hashlib.md5(data).digest()).decode())
        return SimpleNamespace(upload_from_filename=upload)

    # bigquery
    def get_table(self, ref):
        if self.uris is None:
            raise NotFound(ref)
        return SimpleNamespace(
            external_data_configuration=SimpleNamespace(source_uris=self.uris))

    def query(self, sql, job_config=None):
        self.log.append(("query", sql))
        if sql.startswith("SELECT COUNT(*)"):
            if self.count_error:
                raise self.count_error
            return SimpleNamespace(result=lambda: [SimpleNamespace(n=self.rows)])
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
    fake = FakeCloud()
    monkeypatch.setattr(asset, "storage", SimpleNamespace(Client=lambda project: fake))
    monkeypatch.setattr(asset, "bigquery", SimpleNamespace(
        Client=lambda project: fake, QueryJobConfig=lambda **options: options))
    monkeypatch.setattr(asset, "LOCAL_FILE", tmp_path / "ooni_measurements.parquet")
    monkeypatch.setattr(asset, "MANIFEST_FILE", tmp_path / "ooni_measurements.manifest.json")
    monkeypatch.setattr(asset, "PROJECT_ID", "p")
    monkeypatch.setenv("TARGET_ENV", "staging")

    pq.write_table(pa.table({"measurement_id": ["a", "b", "c"]}), asset.LOCAL_FILE)
    write_manifest(asset)
    return fake


def write_manifest(asset, **changes):
    data = asset.LOCAL_FILE.read_bytes()
    asset.MANIFEST_FILE.write_text(json.dumps({
        "parquet_sha256": hashlib.sha256(data).hexdigest(),
        "parquet_bytes": len(data),
        "parquet_rows": 3,
        "bad_files": [],
        **changes,
    }))


def new_object(asset):
    sha12 = hashlib.sha256(asset.LOCAL_FILE.read_bytes()).hexdigest()[:12]
    return f"staging/ooni/ooni_measurements_{sha12}.parquet"


def switch_to(uri):
    return ("CREATE OR REPLACE EXTERNAL TABLE `p.civil_liberties_staging.ooni_measurements`\n"
            f"OPTIONS (format = 'PARQUET', uris = ['{uri}'])")


def test_normal_case(asset, cloud):
    result = asset.materialize().iloc[0]

    name = new_object(asset)
    assert cloud.log == [
        ("upload", name),
        ("query", switch_to(f"gs://civil-liberties-data/{name}")),
        ("query", "SELECT COUNT(*) AS n FROM `p.civil_liberties_staging.ooni_measurements`"),
    ]
    assert f"gs://civil-liberties-data/{name}" != OLD_URI
    assert result["row_count"] == 3
    assert result["gcs_object"] == name
    assert result["parquet_sha256"] == hashlib.sha256(asset.LOCAL_FILE.read_bytes()).hexdigest()


def test_missing_parquet_or_manifest(asset, cloud):
    asset.MANIFEST_FILE.unlink()
    with pytest.raises(FileNotFoundError, match="Missing manifest"):
        asset.materialize()
    asset.LOCAL_FILE.unlink()
    with pytest.raises(FileNotFoundError, match="Missing local OONI Parquet"):
        asset.materialize()
    assert cloud.log == []


def test_changed_parquet(asset, cloud):
    data = bytearray(asset.LOCAL_FILE.read_bytes())
    data[10] ^= 0xFF    # same size, other contents
    asset.LOCAL_FILE.write_bytes(data)
    with pytest.raises(RuntimeError, match="parquet_sha256"):
        asset.materialize()
    assert cloud.log == []


@pytest.mark.parametrize("changes, message", [
    ({"parquet_bytes": 1}, "parquet_bytes"),
    ({"parquet_rows": 4}, "parquet_rows: file 3, manifest 4"),
    ({"bad_files": [{"file": r"11\KE\tor\bad.jsonl.gz", "reason": "cut short"}]},
     "bad.jsonl.gz: cut short"),
])
def test_manifest_that_does_not_fit(asset, cloud, changes, message):
    write_manifest(asset, **changes)
    with pytest.raises(RuntimeError, match=message):
        asset.materialize()
    assert cloud.log == []


@pytest.mark.parametrize("text, message", [
    ("{", "isn't readable JSON"), ('{"bad_files": []}', "has no parquet_bytes")])
def test_unusable_manifest(asset, cloud, text, message):
    asset.MANIFEST_FILE.write_text(text)
    with pytest.raises(RuntimeError, match=message):
        asset.materialize()
    assert cloud.log == []


def test_other_row_count_after_the_switch_gives_the_way_back(asset, cloud):
    cloud.rows = 2
    with pytest.raises(RuntimeError) as error:
        asset.materialize()
    assert "has 2 rows" in str(error.value) and "manifest says 3" in str(error.value)
    assert switch_to(OLD_URI) in str(error.value)


def test_failed_count_gives_the_way_back(asset, cloud):
    cloud.count_error = ValueError("not a Parquet file")
    with pytest.raises(RuntimeError) as error:
        asset.materialize()
    assert switch_to(OLD_URI) in str(error.value)


def test_first_load_has_no_way_back(asset, cloud):
    cloud.uris, cloud.rows = None, 0
    with pytest.raises(RuntimeError, match="no earlier file"):
        asset.materialize()


def test_second_run_uploads_nothing_and_other_contents_stop_it(asset, cloud):
    asset.materialize()
    cloud.log.clear()
    assert asset.materialize().loc[0, "row_count"] == 3
    assert [kind for kind, _ in cloud.log] == ["query", "query"]

    cloud.log.clear()
    cloud.objects[new_object(asset)].md5_hash = "other"
    with pytest.raises(RuntimeError, match="exists with other contents"):
        asset.materialize()
    assert cloud.log == []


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
    assert cloud.log == []


def test_nothing_is_deleted():
    code = ASSET.read_text()
    assert "delete" not in code.split("@bruin\"\"\"")[1].lower()
