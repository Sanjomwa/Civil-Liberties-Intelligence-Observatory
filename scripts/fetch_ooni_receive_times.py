"""Add rows to the receive-time lookup for a new OONI Parquet file (ADR-0018).

    python scripts/fetch_ooni_receive_times.py --parquet <file> --dry-run
    python scripts/fetch_ooni_receive_times.py --parquet <file>

int.ooni_receive_time decides OONI's two date rules from the archive hour in
source_file. For a few measurements, the band, the hour can't decide, and OONI's
measurement_uid is needed. Bruin/assets/reference/ooni_measurement_uid_band_lookup.csv
holds it. The script that made that file in November 2026 isn't in the repository,
so this one follows the description beside it: one request for each report_id, page
after page if there are more, at most one request a second, one retry.

Rows are only ever added at the end, one report at a time, so a run that stops can
be started again. Of OONI's answer only report_id, input and measurement_uid are
looked at, and only what the CSV holds is kept. The screen shows counts.

match_state has the meaning it has in the description. FETCH_FAILED isn't written:
the lookup has one row for each measurement, and rows are never changed, so that
one could never be corrected. Failed requests are counted, the exit code is 1, and
the next run asks again.

Exit codes: 0 every band row is decided; 1 some aren't (a failed request, no result,
more than one result, no report ID or no archive hour); 2 the run stopped.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
import time
from collections import Counter
from collections.abc import Iterable, Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
import requests

LOOKUP = (Path(__file__).resolve().parents[1]
          / "Bruin/assets/reference/ooni_measurement_uid_band_lookup.csv")
COLUMNS = ["report_id", "input", "measurement_uid", "retrieved_at", "http_status", "match_state"]

API = "https://api.ooni.org/"
URL = API + "api/v1/measurements"
SECONDS_BETWEEN_REQUESTS = 1.0
TIMEOUT_SECONDS = 60

ARCHIVE_HOUR = re.compile(r"(\d{10})_[A-Z]{2}_")
HOUR = timedelta(hours=1)
YEAR = timedelta(seconds=31536000)

Key = tuple[str, str]  # report_id and input, '' for a measurement without input


class Failed(Exception):
    """A request without a usable answer. Carries no part of the answer."""


# ---------------------------------------------------------------------------
# WHICH ROWS
# ---------------------------------------------------------------------------
def archive_hour(source_file: str | None) -> datetime | None:
    found = ARCHIVE_HOUR.search(source_file or "")
    if not found:
        return None
    try:
        return datetime.strptime(found.group(1), "%Y%m%d%H").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def in_band(started: datetime, hour: datetime) -> bool:
    """True where the archive hour can't decide OONI's date rules.

    The same limits as in int.ooni_receive_time.sql; tests/test_ooni_receive_times.py
    runs both on the same rows.
    """
    end = hour + HOUR
    return hour - YEAR <= started < end - YEAR or end < started < end + HOUR


def band_rows(parquet: Path) -> tuple[Counter[Key], int, int]:
    """Band rows by key, and the counts of rows without an archive hour or report ID."""
    band: Counter[Key] = Counter()
    no_hour = no_report = 0
    columns = ["report_id", "input", "measurement_start_time", "source_file"]
    with pq.ParquetFile(parquet) as file:
        for batch in file.iter_batches(columns=columns):
            for report_id, input_, started, source_file in zip(
                    *(batch.column(name).to_pylist() for name in columns)):
                hour = archive_hour(source_file)
                if hour is None:
                    no_hour += 1
                elif in_band(started, hour):
                    if report_id:
                        band[report_id, input_ or ""] += 1
                    else:
                        no_report += 1
    return band, no_hour, no_report


def read_lookup(path: Path) -> set[Key]:
    """The keys the lookup holds. Raises if it isn't a file to add rows to."""
    with open(path, encoding="utf-8", newline="") as handle:
        rows = csv.reader(handle)
        if next(rows, None) != COLUMNS:
            raise ValueError(f"{path} doesn't have the columns {', '.join(COLUMNS)}")
        keys = {(row[0], row[1]) for row in rows}
    with open(path, "rb") as handle:
        handle.seek(-1, 2)
        if handle.read(1) != b"\n":
            raise ValueError(f"{path} doesn't end with a line break, so no row can be added")
    return keys


def still_needed(band: Iterable[Key], known: set[Key]) -> set[Key]:
    return set(band) - known


# ---------------------------------------------------------------------------
# OONI'S ANSWER
# ---------------------------------------------------------------------------
class Api:
    """Sends one request at a time, never sooner than a second after the last."""

    def __init__(self, get=requests.get, clock=time.monotonic, sleep=time.sleep):
        self.get, self.clock, self.sleep = get, clock, sleep
        self.last: float | None = None

    def _once(self, url: str, params: dict[str, str] | None) -> tuple[list[Key], list[str], str | None]:
        if self.last is not None:
            wait = self.last + SECONDS_BETWEEN_REQUESTS - self.clock()
            if wait > 0:
                self.sleep(wait)
        self.last = self.clock()
        try:
            answer = self.get(url, params=params, timeout=TIMEOUT_SECONDS)
            if answer.status_code != 200:
                raise Failed
            body = answer.json()
            # From here on, only these three fields exist.
            keys = [(item["report_id"], item.get("input") or "") for item in body["results"]]
            uids = [item["measurement_uid"] for item in body["results"]]
            next_url = (body.get("metadata") or {}).get("next_url")
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
            raise Failed from None
        if not all(isinstance(uid, str) and uid for uid in uids):
            raise Failed
        if next_url is not None and not str(next_url).startswith(API):
            raise Failed
        return keys, uids, next_url

    def page(self, url: str, params: dict[str, str] | None) -> tuple[list[Key], list[str], str | None]:
        try:
            return self._once(url, params)
        except Failed:
            return self._once(url, params)

    def uids(self, report_id: str) -> dict[Key, list[str]]:
        """Every measurement_uid of a report, by key. Raises Failed."""
        found: dict[Key, list[str]] = {}
        url, params = URL, {"report_id": report_id}
        seen = set()
        while url:
            if url in seen:
                raise Failed
            seen.add(url)
            keys, uids, url = self.page(url, params)
            params = None  # next_url already holds them
            for key, uid in zip(keys, uids):
                found.setdefault(key, []).append(uid)
        return found


def lookup_row(key: Key, in_file: int, uids: list[str], retrieved_at: datetime) -> dict[str, Any]:
    if not uids:
        state = "NO_RESULT"
    elif len(uids) == 1 and in_file == 1:
        state = "MATCHED"
    else:
        state = "MULTIPLE_RESULTS"
    return {
        "report_id": key[0],
        "input": key[1],
        "measurement_uid": uids[0] if state == "MATCHED" else "",
        "retrieved_at": retrieved_at.strftime("%Y-%m-%d %H:%M:%S.%f"),
        "http_status": 200,
        "match_state": state,
    }


def look_up(needed: set[Key], band: Counter[Key], api: Api) -> Iterator[list[dict[str, Any]] | None]:
    """The new rows of each report in turn, or None for a report that failed."""
    by_report: dict[str, list[Key]] = {}
    for key in sorted(needed):
        by_report.setdefault(key[0], []).append(key)
    for report_id, keys in by_report.items():
        try:
            found = api.uids(report_id)
        except Failed:
            yield None
            continue
        now = datetime.now(timezone.utc)
        yield [lookup_row(key, band[key], found.get(key, []), now) for key in keys]


# ---------------------------------------------------------------------------
# THE RUN
# ---------------------------------------------------------------------------
def run(parquet: Path, lookup: Path, dry_run: bool, api: Api | None = None) -> int:
    known = read_lookup(lookup)
    band, no_hour, no_report = band_rows(parquet)
    needed = still_needed(band, known)
    reports = len({report_id for report_id, _ in needed})
    print(f"rows in the band: {band.total() + no_report:,}")
    print(f"  without a report ID, so they can't be looked up: {no_report:,}")
    print(f"rows without an archive hour: {no_hour:,}")
    print(f"already in the lookup: {len(set(band) & known):,}")
    print(f"to look up: {len(needed):,}, with at least {reports:,} request(s), "
          f"one a second")
    left = 1 if no_report or no_hour else 0
    if dry_run or not needed:
        print("nothing was requested")
        return left

    states: Counter[str] = Counter()
    failed = 0
    # "a" can only add at the end: no existing byte of the file can change.
    with open(lookup, "a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, COLUMNS, lineterminator="\n")
        for rows in look_up(needed, band, api or Api()):
            if rows is None:
                failed += 1
                continue
            writer.writerows(rows)
            handle.flush()
            states.update(row["match_state"] for row in rows)
    print(f"rows added: {states.total():,}")
    for state, count in sorted(states.items()):
        print(f"  {state}: {count:,}")
    undecided = states.total() - states["MATCHED"]
    if undecided:
        print(f"{undecided:,} of them stay undecided; no_undetermined_date_rule_state will "
              "stop a rebuild on them")
    print(f"reports whose request failed twice: {failed:,}")
    return 1 if failed or undecided else left


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Look up OONI's receive time for the rows of a new Parquet file that need it.")
    parser.add_argument("--parquet", type=Path, required=True)
    parser.add_argument("--lookup", type=Path, default=LOOKUP)
    parser.add_argument("--dry-run", action="store_true", help="count only; send no request")
    args = parser.parse_args(argv)
    try:
        return run(args.parquet, args.lookup, args.dry_run)
    except (OSError, ValueError) as exc:
        print(f"STOPPED. {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
