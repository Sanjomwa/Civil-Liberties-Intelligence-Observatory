"""The list of OONI files, Bruin/config/ooni_files.json, and the rules it has to meet.

One entry for each Parquet file in the bucket. Together the released ones are the
live data. Read by the load step (Bruin/assets/load/ooni_to_gcs.py), the private
build (Bruin/scripts/private_build/private_ooni.py) and the price guard
(Bruin/scripts/safe_run/safe_materialize.py). Standard library only.

An entry has:
  first_day, last_day  the UTC days it covers, both included
  object               its name in the bucket
  bytes, md5           as the bucket gives them
  rows                 rows in the file
  sha256, manifest     from the reader's manifest; null only for the file that was
                       uploaded before manifests existed
  released             true once the file may be loaded into the live tables. Left
                       out means false. Only an edit of the list changes it.
  note                 optional
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

FILE_LIST = Path(__file__).resolve().parents[1] / "Bruin/config/ooni_files.json"

NEEDED = {"first_day", "last_day", "object", "bytes", "md5", "rows", "sha256", "manifest"}
OPTIONAL = {"released", "note"}
FILE_WITHOUT_MANIFEST = "staging/ooni/ooni_measurements.parquet"


class FileListError(RuntimeError):
    """The list breaks one of its rules. Nothing was loaded."""


def object_name(sha256: str) -> str:
    """Each version of a file has its own name, so none is ever overwritten."""
    return f"staging/ooni/ooni_measurements_{sha256[:12]}.parquet"


def _count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _check_entry(entry: Any, number: int) -> dict[str, Any]:
    def stop(problem: str) -> None:
        raise FileListError(f"Entry {number} of {FILE_LIST.name}: {problem}")

    if not isinstance(entry, dict):
        stop("isn't an object")
    if missing := sorted(NEEDED - set(entry)):
        stop(f"has no {', '.join(missing)}")
    if unknown := sorted(set(entry) - NEEDED - OPTIONAL):
        stop(f"has unknown fields: {', '.join(unknown)}")

    checked = {"released": False, "note": None, **entry}
    for field in ("first_day", "last_day"):
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(entry[field])):
            stop(f"{field} isn't a day like 2025-07-01")
        try:
            checked[field] = date.fromisoformat(entry[field])
        except ValueError:
            stop(f"{field} isn't a day in the calendar")
    if checked["last_day"] < checked["first_day"]:
        stop("last_day is before first_day")
    for field in ("bytes", "rows"):
        if not _count(entry[field]):
            stop(f"{field} isn't a whole number above 0")
    if not re.fullmatch(r"[A-Za-z0-9+/]{22}==", str(entry["md5"])):
        stop("md5 isn't an MD5 as the bucket gives it (24 characters, base64)")
    if not isinstance(checked["released"], bool):
        stop("released isn't true or false")

    if entry["object"] == FILE_WITHOUT_MANIFEST:
        if entry["sha256"] is not None or entry["manifest"] is not None:
            stop("this file has no manifest; sha256 and manifest have to be null")
        return checked
    if not re.fullmatch(r"[0-9a-f]{64}", str(entry["sha256"])):
        stop("sha256 isn't a SHA-256")
    if not re.fullmatch(r"[\w.-]+\.manifest\.json", str(entry["manifest"])):
        stop("manifest isn't the name of a manifest file")
    if entry["object"] != object_name(entry["sha256"]):
        stop(f"object has to be {object_name(entry['sha256'])}, from its SHA-256")
    return checked


def check_periods(entries: list[dict[str, Any]]) -> None:
    """Each period has to begin on the day after the one before it ends."""
    ordered = sorted(entries, key=lambda entry: entry["first_day"])
    for before, after in zip(ordered, ordered[1:]):
        expected = before["last_day"] + timedelta(days=1)
        names = f"{before['object']} ends on {before['last_day']}, {after['object']} " \
                f"begins on {after['first_day']}"
        if after["first_day"] < expected:
            raise FileListError(f"Two periods overlap: {names}")
        if after["first_day"] > expected:
            raise FileListError(f"There is a gap between two periods: {names}")


def read_file_list(path: Path | None = None) -> list[dict[str, Any]]:
    """Every entry, checked and in order of time. Days are dates."""
    path = path or FILE_LIST
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise FileListError(f"{path} can't be read: {exc}") from exc
    if not isinstance(raw, list) or not raw:
        raise FileListError(f"{path} isn't a list with at least one file")
    entries = [_check_entry(entry, number) for number, entry in enumerate(raw, start=1)]
    if len({entry["object"] for entry in entries}) != len(entries):
        raise FileListError("The same object is listed twice")
    check_periods(entries)
    return sorted(entries, key=lambda entry: entry["first_day"])


def released_files(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [entry for entry in entries if entry["released"]]


# Building stg.ooni_measurements reads the files themselves, which a dry run can't
# price. It billed 61.47 GiB (job of 2026-07-06) with one file of this size.
BASE_TABLE_GIB = 61.5
BASE_TABLE_FILE_BYTES = 15_630_526_771


def growth(entries: list[dict[str, Any]]) -> float:
    """The size of these files against the one the price was measured with."""
    return sum(entry["bytes"] for entry in entries) / BASE_TABLE_FILE_BYTES
