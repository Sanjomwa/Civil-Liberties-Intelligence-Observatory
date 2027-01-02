"""The rules of the list of OONI files (Bruin/config/ooni_files.json). Offline."""

import json
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import ooni_file_list as files  # noqa: E402

FIRST = {
    "first_day": "2023-06-01", "last_day": "2025-06-30",
    "object": files.FILE_WITHOUT_MANIFEST, "bytes": 100, "md5": "A" * 22 + "==",
    "rows": 10, "sha256": None, "manifest": None, "released": True,
}


def new(first_day, last_day, sha="b", **changes):
    return {
        "first_day": first_day, "last_day": last_day,
        "object": f"staging/ooni/ooni_measurements_{sha * 12}.parquet", "bytes": 50,
        "md5": "B" * 22 + "==", "rows": 5, "sha256": sha * 64,
        "manifest": "july.manifest.json", "released": False, **changes,
    }


JULY = new("2025-07-01", "2025-07-31")


@pytest.fixture
def read(tmp_path):
    def read(*entries):
        path = tmp_path / "ooni_files.json"
        path.write_text(json.dumps(list(entries)))
        return files.read_file_list(path)
    return read


def test_the_list_in_the_repository_is_valid_and_starts_with_the_file_in_use():
    first = files.read_file_list()[0]
    assert (first["object"], first["bytes"], first["md5"], first["rows"]) == (
        "staging/ooni/ooni_measurements.parquet", 15_630_526_771,
        "DBuHSg+dfZiDL+L92Fdqvg==", 1_354_848)
    assert (first["first_day"], first["last_day"]) == (date(2023, 6, 1), date(2025, 6, 30))
    assert first["manifest"] is None and "none" in first["note"]


def test_periods_that_follow_each_other_are_sorted_by_time(read):
    august = new("2025-08-01", "2025-08-31", "c")
    assert [e["first_day"].month for e in read(august, FIRST, JULY)] == [6, 7, 8]


@pytest.mark.parametrize("first_day, message", [
    ("2025-06-30", "overlap"), ("2024-01-01", "overlap"), ("2025-07-02", "gap")])
def test_overlap_and_gap_stop(read, first_day, message):
    with pytest.raises(files.FileListError, match=message):
        read(FIRST, new(first_day, "2025-07-31"))


def test_a_new_entry_is_not_released_unless_it_says_so(read):
    july = {key: value for key, value in JULY.items() if key != "released"}
    assert [e["released"] for e in read(FIRST, july)] == [True, False]
    assert len(files.released_files(read(FIRST, july))) == 1


@pytest.mark.parametrize("changes, message", [
    ({"first_day": "1 July 2025"}, "first_day isn't a day"),
    ({"first_day": "2025-07-32"}, "first_day isn't a day"),
    ({"last_day": "2025-06-30"}, "last_day is before"),
    ({"bytes": 0}, "bytes isn't"), ({"rows": "5"}, "rows isn't"), ({"rows": True}, "rows isn't"),
    ({"md5": "d41d8cd98f00b204e9800998ecf8427e"}, "md5 isn't"),
    ({"released": "true"}, "released isn't"),
    ({"sha256": None}, "sha256 isn't"), ({"manifest": None}, "manifest isn't"),
    ({"manifest": "../x.manifest.json"}, "manifest isn't"),
    ({"object": "staging/ooni/ooni_measurements_new.parquet"}, "object has to be"),
    ({"sha": "x"}, "unknown fields: sha"),
])
def test_an_entry_that_breaks_a_rule_stops(read, changes, message):
    with pytest.raises(files.FileListError, match=message):
        read(FIRST, {**JULY, **changes})


def test_missing_field_double_object_and_unreadable_list_stop(read, tmp_path):
    with pytest.raises(files.FileListError, match="has no md5"):
        read({key: value for key, value in FIRST.items() if key != "md5"})
    with pytest.raises(files.FileListError, match="listed twice"):
        read(JULY, {**JULY, "first_day": "2025-08-01", "last_day": "2025-08-31"})
    with pytest.raises(files.FileListError, match="at least one file"):
        read()
    (tmp_path / "broken.json").write_text("[")
    with pytest.raises(files.FileListError, match="can't be read"):
        files.read_file_list(tmp_path / "broken.json")
