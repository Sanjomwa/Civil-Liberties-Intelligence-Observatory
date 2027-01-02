"""The OONI reader keeps every record or names what it couldn't (TD-191).

Offline, with small invented files. Covers scripts/local_ingest_ooni.py and the
Bruin asset that calls it, raw.ooni_conflict_measurements
(Bruin/assets/ingest/ooni_raw.py).
"""

import errno
import gzip
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import types
from pathlib import Path, PurePosixPath, PureWindowsPath

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import local_ingest_ooni as reader  # noqa: E402

ASSET = ROOT / "Bruin/assets/ingest/ooni_raw.py"
GOOD = r"10\KE\signal\good.jsonl.gz"
BAD = r"11\KE\tor\bad.jsonl.gz"


def record(n=0, **changes):
    return {
        "report_id": f"R{n}",
        "probe_cc": "KE",
        "probe_asn": "AS36926",
        "test_name": "signal",
        "measurement_start_time": "2024-06-25 10:00:00",
        "test_keys": {"n": n},
        **changes,
    }


def packed(*lines):
    """Gzip the lines. A dict becomes JSON, text and bytes go in as they are."""
    raw = [line if isinstance(line, bytes)
           else (line if isinstance(line, str) else json.dumps(line)).encode()
           for line in lines]
    return gzip.compress(b"".join(line + b"\n" for line in raw), mtime=0)


class Case:
    def __init__(self, tmp_path):
        self.root = tmp_path / "in"
        self.out = tmp_path / "out" / "ooni_measurements.parquet"
        self.manifest = tmp_path / "out" / "ooni_measurements.manifest.json"

    def put(self, source_file, data):
        path = self.root.joinpath(*source_file.split("\\"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def run(self, **options):
        return reader.run_ingest(self.root, self.out, **options)

    def rows(self):
        return pq.read_table(self.out).to_pylist()

    def put_old_output(self):
        self.out.parent.mkdir(parents=True, exist_ok=True)
        self.out.write_bytes(b"old parquet")
        self.manifest.write_bytes(b"old manifest")

    def assert_old_output_untouched(self):
        assert self.out.read_bytes() == b"old parquet"
        assert self.manifest.read_bytes() == b"old manifest"
        assert not list(self.out.parent.glob("*.partial"))


@pytest.fixture
def case(tmp_path):
    return Case(tmp_path)


@pytest.fixture(autouse=True)
def variables_as_bruin_gives_them(monkeypatch):
    monkeypatch.setenv("BRUIN_VARS", json.dumps({
        "start_date": reader.DEFAULT_START_DATE, "end_date": reader.DEFAULT_END_DATE}))


def load_asset():
    spec = importlib.util.spec_from_file_location("ooni_raw_under_test", ASSET)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- bad files ---------------------------------------------------------------

def damaged(where):
    # Text that doesn't compress to nothing, so the damage lands inside the data.
    lines = [record(n, note=hashlib.sha256(str(n).encode()).hexdigest()) for n in range(400)]
    data = bytearray(packed(*lines))
    if where == "middle":
        middle = len(data) // 2
        data[middle:middle + 8] = bytes(b ^ 0xFF for b in data[middle:middle + 8])
    elif where == "checksum":
        data[-8] ^= 0xFF
    elif where == "end":
        del data[len(data) * 2 // 3:]
    return bytes(data)


BAD_FILES = {
    "not gzip": (b"<html>Service unavailable</html>", "not gzip"),
    "0 bytes": (b"", "empty, 0 bytes"),
    "gzip with nothing inside": (gzip.compress(b""), "empty, no lines"),
    "cut short": (damaged("end"), "cut short"),
    "damaged": (damaged("middle"), "damaged"),
    "wrong checksum": (damaged("checksum"), "damaged"),
    "not UTF-8": (packed(record(1), b'{"report_id": "\xff"}'), "line 2 isn't UTF-8"),
    "half a surrogate pair": (
        packed(record(1), r'{"probe_cc": "KE", "input": "\ud800", '
                          r'"measurement_start_time": "2024-06-25 10:00:00"}'),
        "line 2 holds text that can't be stored"),
}


@pytest.mark.parametrize("name", BAD_FILES)
def test_bad_file_fails_the_run_by_name_and_keeps_old_output(case, name):
    data, reason = BAD_FILES[name]
    case.put(GOOD, packed(record()))
    case.put(BAD, data)
    case.put(r"12\KE\tor\also_bad.jsonl.gz", b"not gzip either")
    case.put_old_output()

    with pytest.raises(reader.IngestError) as error:
        case.run()

    message = str(error.value)
    assert f"{BAD}: " in message and reason in message
    # Reading went on after the first bad file, so the list is the whole one.
    assert r"12\KE\tor\also_bad.jsonl.gz" in message
    case.assert_old_output_untouched()


@pytest.mark.parametrize("name", BAD_FILES)
def test_allow_bad_files_keeps_none_of_their_rows_and_lists_them(case, name):
    data, reason = BAD_FILES[name]
    case.put(GOOD, packed(record()))
    case.put(BAD, data)

    manifest = case.run(allow_bad_files=True)

    assert {row["source_file"] for row in case.rows()} == {GOOD}
    assert [item["file"] for item in manifest["bad_files"]] == [BAD]
    assert reason in manifest["bad_files"][0]["reason"]
    assert (manifest["files_read"], manifest["records_read"]) == (1, 1)
    assert json.loads(case.manifest.read_text()) == manifest


def test_command_line_exits_with_an_error_and_the_name(case, monkeypatch, capsys):
    case.put(GOOD, packed(record()))
    case.put(BAD, b"not gzip")
    command = ["x", "--root", str(case.root), "--out-file", str(case.out), "--workers", "1"]

    monkeypatch.setattr(sys, "argv", command)
    with pytest.raises(SystemExit) as stop:
        reader.main()
    assert BAD in str(stop.value.code)
    assert not case.out.exists()

    monkeypatch.setattr(sys, "argv", [*command, "--allow-bad-files"])
    reader.main()
    assert len(case.rows()) == 1
    assert BAD in capsys.readouterr().out


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0,
                    reason="root can open every folder")
def test_folder_that_cannot_be_opened_stops_the_run(case):
    case.put(GOOD, packed(record()))
    folder = case.put(r"11\KE\tor\b.jsonl.gz", packed(record(1))).parent
    folder.chmod(0)
    try:
        with pytest.raises(PermissionError):
            case.run()
    finally:
        folder.chmod(0o755)


def test_unexpected_error_names_the_file_and_line(case, monkeypatch):
    def fail(*args):
        raise KeyError("oops")

    case.put(GOOD, packed("[]", record()))
    monkeypatch.setattr(reader, "build_row", fail)
    with pytest.raises(reader.IngestError, match="good.jsonl.gz, line 2: KeyError"):
        case.run()


# --- records -----------------------------------------------------------------

def test_every_record_left_out_is_counted_by_reason_and_lines_are_named(case, capsys):
    case.put(GOOD, packed(
        record(1),
        '{"report_id": "cut',
        "null",
        "[1, 2]",
        record(2, probe_cc="UG"),
        record(3, probe_cc="ke"),
        record(4, measurement_start_time="2022-01-01 00:00:00"),
        record(5, measurement_start_time="yesterday"),
        record(6, measurement_start_time=None),
        record(7),
    ))

    manifest = case.run()

    assert [row["report_id"] for row in case.rows()] == ["R1", "R7"]
    assert manifest["records_read"] == 10
    assert manifest["records_kept"] == manifest["parquet_rows"] == 2
    assert manifest["records_left_out"] == {
        "broken_json": 1,
        "not_an_object": 2,
        "unreadable_time": 2,
        "outside_window": 1,
        "other_country": 2,
    }
    assert manifest["lines_that_are_not_records"] == [
        {"file": GOOD, "line": 2, "reason": "broken_json"},
        {"file": GOOD, "line": 3, "reason": "not_an_object"},
        {"file": GOOD, "line": 4, "reason": "not_an_object"},
    ]
    assert f"{GOOD}, line 2: " in capsys.readouterr().out


def test_input_and_failure_that_are_not_text_become_compact_json(case):
    case.put(GOOD, packed(
        record(1, input=["a", {"b": 1}], failure={"code": 7}),
        record(2, input=' ["a", 1] ', failure=""),
        record(3, input=None, failure=None),
        record(4, input=5, failure=False, test_version=3),
    ))

    manifest = case.run()

    assert [(row["input"], row["failure"]) for row in case.rows()] == [
        ('["a",{"b":1}]', '{"code":7}'),
        (' ["a", 1] ', ""),
        (None, None),
        ("5", "false"),
    ]
    counts = manifest["values_stored_as_json_text"]
    assert (counts["input"], counts["failure"], counts["test_version"]) == (2, 2, 1)
    assert counts["report_id"] == 0


WINDOW_EDGES = [
    ("2023-05-31T23:59:59Z", False),
    ("2023-06-01T00:00:00Z", True),
    ("2025-06-30T00:00:01Z", True),
    ("2025-06-30T23:59:59.999999Z", True),
    ("2025-07-01T00:00:00Z", False),
    ("2025-07-01T02:00:00+03:00", True),
]


@pytest.mark.parametrize("through", ["script", "asset"])
def test_last_day_of_the_window_is_read_to_its_end(case, monkeypatch, through):
    case.put(GOOD, packed(*(
        record(n, measurement_start_time=time) for n, (time, _) in enumerate(WINDOW_EDGES))))

    if through == "script":
        case.run()
    else:
        asset = load_asset()
        monkeypatch.setattr(asset, "ROOT", case.root)
        monkeypatch.setattr(asset, "OUT_FILE", case.out)
        frame = asset.materialize()
        assert frame.loc[0, "rows_written"] == 4
        assert frame.loc[0, "status"] == "success"

    assert [row["report_id"] for row in case.rows()] == [
        f"R{n}" for n, (_, kept) in enumerate(WINDOW_EDGES) if kept]


# --- measurement_id ----------------------------------------------------------

# Made by hand from the formula in stg.ooni.sql, with `printf '%s' ... | sha256sum`:
#   10\KE\signal\a.jsonl.gz|R1|{"report_id":"R1",...,"note":"K\u00e9a"}
#   10\KE\signal\a.jsonl.gz||{"probe_cc":"KE",...}      (no report_id)
ID_LINES = [
    '{"report_id": "R1", "probe_cc": "KE", "test_name": "signal", '
    '"measurement_start_time": "2024-06-25 10:00:00", "input": null, "note": "Kéa"}',
    '{"probe_cc": "KE", "test_name": "signal", '
    '"measurement_start_time": "2024-06-25 11:00:00"}',
]
ID_VALUES = [
    "9094cb108d7f7b396f7b856b4ae93dd70a2d06fe469e3b719326fb44b4612a4c",
    "683593a8ecdbe2a1f2e1abd15f5cc0f24048e7f36eb8fa3fbd32636167049f8d",
]


def test_ids_follow_the_staging_formula(case):
    case.put(r"10\KE\signal\a.jsonl.gz", packed(*ID_LINES))
    case.run()
    assert [row["measurement_id"] for row in case.rows()] == ID_VALUES


def test_staging_still_uses_the_formula_the_reader_copies():
    sql = (ROOT / "Bruin/assets/staging/stg.ooni.sql").read_text()
    assert "".join(sql.split()).count(
        "TO_HEX(SHA256(CONCAT(IFNULL(source_file,''),'|',IFNULL(report_id,''),'|',"
        "IFNULL(raw_measurement,''))))") == 1


def test_own_id_is_used_as_text_and_measurement_uid_is_not(case):
    case.put(r"10\KE\signal\a.jsonl.gz", packed(
        record(1, id="590d9105-ebf1"),
        record(2, id=42),
        record(3, id=""),
        record(4, measurement_uid="2024_KE_signal_uid"),
    ))
    case.run()
    ids = [row["measurement_id"] for row in case.rows()]
    assert ids[:2] == ["590d9105-ebf1", "42"]
    assert all(len(value) == 64 for value in ids[2:])


def test_source_file_is_the_same_on_linux_and_windows():
    linux = reader.relative_source_path(
        PurePosixPath("/data/ooni/18/KE/whatsapp/a.jsonl.gz"), PurePosixPath("/data/ooni"))
    windows = reader.relative_source_path(
        PureWindowsPath(r"C:\ooni\18\KE\whatsapp\a.jsonl.gz"), PureWindowsPath(r"C:\ooni"))
    assert linux == windows == r"18\KE\whatsapp\a.jsonl.gz"


# --- the output --------------------------------------------------------------

def fail_on_call(monkeypatch, target, name, call):
    real, calls = getattr(target, name), []

    def wrapper(*args, **kwargs):
        calls.append(1)
        if len(calls) == call:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(*args, **kwargs)

    monkeypatch.setattr(target, name, wrapper)


@pytest.mark.parametrize("target, name, call, chunk", [
    (pq.ParquetWriter, "write_table", 1, 2),    # the shard, a full row group
    (pq.ParquetWriter, "write_table", 1, 9),    # the shard, its last rows
    (pq.ParquetWriter, "write_table", 2, 9),    # the final file
    (Path, "write_text", 1, 9),                 # the manifest
    (os, "replace", 1, 9),                      # the rename
])
def test_disk_full_stops_the_run_and_keeps_old_output(
        case, monkeypatch, target, name, call, chunk):
    case.put(GOOD, packed(record(1), record(2)))
    case.put_old_output()
    fail_on_call(monkeypatch, target, name, call)

    with pytest.raises(OSError, match="No space left"):
        case.run(row_chunk_size=chunk)
    case.assert_old_output_untouched()


def test_new_output_replaces_the_old_one_and_the_manifest_describes_it(case):
    case.put(GOOD, packed(record(1), record(2, test_name="tor")))
    case.put_old_output()

    case.run()

    manifest = json.loads(case.manifest.read_text())
    assert manifest["parquet_sha256"] == hashlib.sha256(case.out.read_bytes()).hexdigest()
    assert manifest["parquet_bytes"] == case.out.stat().st_size
    assert manifest["parquet_rows"] == len(case.rows()) == 2
    assert manifest["rows_by_test_name"] == {"signal": 1, "tor": 1}
    assert manifest["bad_files"] == []
    assert (manifest["start_date"], manifest["end_date"]) == ("2023-06-01", "2025-06-30")
    assert manifest["probe_cc"] == "KE"
    assert manifest["root"] == str(case.root.resolve())
    assert manifest["started_at"] <= manifest["finished_at"]
    assert manifest["reader_sha256"] == hashlib.sha256(
        (ROOT / "scripts/local_ingest_ooni.py").read_bytes()).hexdigest()
    assert manifest["pyarrow_version"] == pa.__version__
    assert not list(case.out.parent.rglob("*.partial"))


def test_only_this_runs_shards_are_merged(case):
    case.put(GOOD, packed(record(1)))
    case.run()
    old_shard = case.out.read_bytes()
    for name in ("shard_00000.parquet", "shard_00001.parquet", "run_old/shard_00000.parquet"):
        path = case.out.parent / "_shards" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(old_shard)

    case.put(GOOD, packed(record(2)))
    case.run()
    assert [row["report_id"] for row in case.rows()] == ["R2"]

    case.run(clean=True)
    assert not list((case.out.parent / "_shards").rglob("*.parquet"))


@pytest.mark.parametrize("folder", ["missing", "empty"])
def test_missing_or_empty_input_folder_is_an_error(case, monkeypatch, folder):
    if folder == "empty":
        case.root.mkdir()
    case.put_old_output()
    asset = load_asset()
    monkeypatch.setattr(asset, "ROOT", case.root)
    monkeypatch.setattr(asset, "OUT_FILE", case.out)

    with pytest.raises(FileNotFoundError):
        asset.materialize()
    case.assert_old_output_untouched()


def test_no_rows_kept_is_an_error(case):
    case.put(GOOD, packed(record(probe_cc="UG")))
    case.put_old_output()
    with pytest.raises(reader.IngestError, match="No rows"):
        case.run()
    case.assert_old_output_untouched()


def test_row_groups_hold_at_most_2000_rows_in_snappy(case):
    case.put(GOOD, packed(*(record(n) for n in range(2001))))
    case.put(r"11\KE\signal\b.jsonl.gz", packed(record(9001)))
    case.run()
    metadata = pq.read_metadata(case.out)
    assert [metadata.row_group(i).num_rows for i in range(metadata.num_row_groups)] == [2000, 2]
    assert metadata.row_group(0).column(0).compression == "SNAPPY"
    assert pq.read_schema(case.out).equals(reader.SCHEMA)


# --- workers and the asset ---------------------------------------------------

@pytest.fixture
def plain_main(monkeypatch):
    """A worker process runs the parent's __main__ file again when it starts. The
    dashboard tests leave a Streamlit page there, which then crashes the worker."""
    monkeypatch.setitem(sys.modules, "__main__", types.ModuleType("__main__"))


def test_one_worker_and_two_give_the_same_rows(case, tmp_path, monkeypatch, plain_main):
    for n in range(7):
        case.put(rf"0{n}\KE\signal\f{n}.jsonl.gz",
                 packed(*(record(10 * n + i) for i in range(n + 1)), "null"))

    def read(workers):
        out = tmp_path / f"w{workers}" / "ooni_measurements.parquet"
        manifest = reader.run_ingest(case.root, out, workers=workers, batch_size=2,
                                     row_chunk_size=3)
        rows = pq.read_table(out).drop_columns(["extracted_at"]).to_pylist()
        same = ("records_read", "records_left_out", "rows_by_test_name",
                "lines_that_are_not_records")
        return rows, {key: manifest[key] for key in same}

    two = read(2)

    def no_pool(*args, **kwargs):
        raise AssertionError("one worker must not start a process pool")

    monkeypatch.setattr(reader, "ProcessPoolExecutor", no_pool)
    one = read(1)
    assert len(one[0]) == 28
    assert one == two


def test_bad_file_in_a_worker_process_is_reported_too(case, plain_main):
    case.put(GOOD, packed(record()))
    case.put(BAD, b"not gzip")
    case.put_old_output()
    with pytest.raises(reader.IngestError, match="bad.jsonl.gz"):
        case.run(workers=2, batch_size=1)
    case.assert_old_output_untouched()


def test_asset_uses_one_worker_and_never_allows_bad_files(case, monkeypatch):
    asset = load_asset()
    assert asset.run_ingest is reader.run_ingest

    calls = []
    monkeypatch.setattr(
        asset, "run_ingest", lambda **options: calls.append(options) or {"parquet_rows": 1})
    monkeypatch.setenv("BRUIN_VARS", '{"start_date": "2024-01-01", "end_date": "2024-02-29"}')
    asset.materialize()
    assert calls[0]["workers"] == 1
    assert "allow_bad_files" not in calls[0]
    # The period comes from the run, not from a constant.
    assert (calls[0]["start_date"], calls[0]["end_date"]) == ("2024-01-01", "2024-02-29")


@pytest.mark.parametrize("variables", [None, "", "{}", '{"start_date": "2024-01-01"}'])
def test_asset_reads_nothing_without_a_period(monkeypatch, variables):
    asset = load_asset()
    monkeypatch.setattr(asset, "run_ingest", lambda **options: pytest.fail("it read files"))
    if variables is None:
        monkeypatch.delenv("BRUIN_VARS", raising=False)
    else:
        monkeypatch.setenv("BRUIN_VARS", variables)
    with pytest.raises(RuntimeError, match="BRUIN_VARS has no .*end_date"):
        asset.materialize()


@pytest.mark.parametrize("folder, code", [
    # From the asset's own folder.
    (ASSET.parent, "import ooni_raw as m"),
    # As Bruin does it: the repo root on the path, the asset by its module name.
    (Path("/"), f"import sys, importlib; sys.path.insert(0, {str(ROOT)!r}); "
                "m = importlib.import_module('Bruin.assets.ingest.ooni_raw')"),
])
def test_asset_imports_without_scripts_on_the_path(folder, code):
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    done = subprocess.run(
        [sys.executable, "-c", code + "; print(m.run_ingest.__module__)"],
        cwd=folder, env=env, capture_output=True, text=True)
    assert done.stdout.strip() == "local_ingest_ooni", done.stderr
