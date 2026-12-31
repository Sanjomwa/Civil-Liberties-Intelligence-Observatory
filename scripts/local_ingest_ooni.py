"""Read OONI's hourly .jsonl.gz files into one Parquet file and its manifest.

This is the only reader. Run it from the command line, or through the Bruin asset
raw.ooni_conflict_measurements (Bruin/assets/ingest/ooni_raw.py), which calls
run_ingest() with its own paths.

A run either brings in every record and says so in numbers, or stops and names the
files at fault. The old Parquet file and its manifest stay as they are until the
new ones are complete (TD-191).
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import multiprocessing
import os
import shutil
import tempfile
import zlib
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePath
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq


# ---------------------------------------------------------------------------
# DEFAULT CONFIG
# ---------------------------------------------------------------------------
DEFAULT_ROOT = Path(r"C:\ooni-kenya-censorship")
DEFAULT_OUT_DIR = DEFAULT_ROOT / "processed"
DEFAULT_FINAL_OUT = DEFAULT_OUT_DIR / "ooni_measurements.parquet"

DEFAULT_START_DATE = "2023-06-01"
DEFAULT_END_DATE = "2025-06-30"
DEFAULT_PROBE_CC = "KE"

NUM_WORKERS = max(2, (os.cpu_count() or 4) - 2)
DEFAULT_ROW_CHUNK_SIZE = 2_000


# ---------------------------------------------------------------------------
# HARD SCHEMA CONTRACT
# ---------------------------------------------------------------------------
SCHEMA = pa.schema(
    [
        ("measurement_id", pa.string()),
        ("report_id", pa.string()),
        ("input", pa.string()),
        ("probe_cc", pa.string()),
        ("probe_asn", pa.int64()),
        ("probe_network_name", pa.string()),
        ("test_name", pa.string()),
        ("test_version", pa.string()),
        ("measurement_start_time", pa.timestamp("us", tz="UTC")),
        ("test_start_time", pa.timestamp("us", tz="UTC")),
        ("measurement_date", pa.date32()),
        ("failure", pa.string()),
        ("raw_test_keys", pa.string()),
        ("raw_measurement", pa.string()),
        ("source_file", pa.string()),
        ("extracted_at", pa.timestamp("us", tz="UTC")),
    ]
)

# Columns copied from the record as text. A value that isn't text is stored as
# compact JSON and counted, one count for each column.
TEXT_COLUMNS = ("report_id", "input", "probe_network_name",
                "test_name", "test_version", "failure")

# Every reason for leaving a record out, in the order they are checked. A record
# is counted once, under the first that applies.
DROP_REASONS = {
    "broken_json": "line isn't readable JSON",
    "not_an_object": "line is JSON, but not an object",
    "unreadable_time": "no readable start time",
    "outside_window": "started outside the window",
    "other_country": "another country",
}


# ---------------------------------------------------------------------------
# ERRORS AND COUNTS
# ---------------------------------------------------------------------------
class IngestError(RuntimeError):
    """The run stopped. The old Parquet file and manifest weren't touched."""


class BadFile(Exception):
    """One input file can't be read in full, so none of its rows are kept."""


@dataclass
class Tally:
    """What was read, kept and left out. Bad files count only as bad files."""

    files_read: int = 0
    records_read: int = 0
    records_kept: int = 0
    dropped: Counter = field(default_factory=Counter)
    stored_as_json: Counter = field(default_factory=Counter)
    rows_by_test: Counter = field(default_factory=Counter)
    dropped_lines: list[dict[str, Any]] = field(default_factory=list)
    bad_files: list[dict[str, str]] = field(default_factory=list)

    def add(self, other: Tally) -> None:
        self.files_read += other.files_read
        self.records_read += other.records_read
        self.records_kept += other.records_kept
        self.dropped.update(other.dropped)
        self.stored_as_json.update(other.stored_as_json)
        self.rows_by_test.update(other.rows_by_test)
        self.dropped_lines.extend(other.dropped_lines)
        self.bad_files.extend(other.bad_files)


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------
def parse_time(value: Any) -> datetime | None:
    if not value:
        return None

    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def measurement_time(obj: dict[str, Any]) -> datetime | None:
    return parse_time(
        obj.get("measurement_start_time")
        or obj.get("test_start_time")
        or obj.get("started_at")
    )


def safe_int(value: Any) -> int | None:
    try:
        if value in (None, ""):
            return None
        return int(str(value).replace("AS", "").strip())
    except (TypeError, ValueError):
        return None


def compact_json(value: Any) -> str:
    return json.dumps(value, default=str, separators=(",", ":"))


def as_text(value: Any) -> str | None:
    """Text and null stay exactly as they are; anything else becomes compact JSON."""
    if value is None or isinstance(value, str):
        return value
    return compact_json(value)


def relative_source_path(file_path: PurePath, root: PurePath) -> str:
    # Always backslashes, on every system. Today's IDs are hashes that include this
    # path, and the files behind them were read on Windows
    # (18\KE\whatsapp\2025...jsonl.gz). With "/", every ID would change.
    return "\\".join(file_path.relative_to(root).parts)


def stable_measurement_id(
    own_id: Any,
    source_file: str | None,
    report_id: str | None,
    raw_measurement: str | None,
) -> str:
    """The record's own id or, without one, the formula in stg.ooni.sql.

    The formula gets exactly the three strings that are written to the row, so
    reading the same files again gives the same IDs as today.

    `measurement_uid`, OONI's own identifier, is deliberately not used. Adopting it
    would change IDs, so it would be a decision of its own.
    """
    if own_id:
        return as_text(own_id)

    payload = "|".join((source_file or "", report_id or "", raw_measurement or ""))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_row(obj: dict[str, Any], source_file: str, started: datetime) -> dict[str, Any]:
    text = {column: as_text(obj.get(column)) for column in TEXT_COLUMNS}
    raw_measurement = compact_json(obj)

    row = {
        **text,
        "measurement_id": stable_measurement_id(
            obj.get("id"), source_file, text["report_id"], raw_measurement),
        "probe_cc": obj.get("probe_cc"),
        "probe_asn": safe_int(obj.get("probe_asn") or obj.get("asn")),
        "measurement_start_time": started,
        "test_start_time": parse_time(obj.get("test_start_time")),
        "measurement_date": started.date(),
        "raw_test_keys": compact_json(obj.get("test_keys") or {}),
        "raw_measurement": raw_measurement,
        "source_file": source_file,
        "extracted_at": datetime.now(timezone.utc),
    }

    # JSON can hold half a surrogate pair, which UTF-8 and so Parquet can't. Finding
    # it here, and not while writing, lets the error name the line.
    for column in (*TEXT_COLUMNS, "measurement_id"):
        if row[column]:
            row[column].encode("utf-8")

    return row


def file_sha256(path: Path) -> str:
    with open(path, "rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def manifest_path(parquet: Path) -> Path:
    return parquet.with_suffix(".manifest.json")


def partial_path(path: Path) -> Path:
    return path.with_name(path.name + ".partial")


def find_input_files(root: Path) -> list[Path]:
    # os.walk with onerror, because Path.rglob skips a folder it may not open
    # without saying so.
    def stop(error: OSError) -> None:
        raise error

    return sorted(
        Path(folder) / name
        for folder, _, names in os.walk(root, onerror=stop)
        for name in names
        if name.endswith(".jsonl.gz")
    )


# ---------------------------------------------------------------------------
# ONE FILE
# ---------------------------------------------------------------------------
def read_file(
    file_path: Path,
    root: Path,
    start_at: datetime,
    end_at: datetime,
    probe_cc: str,
) -> tuple[pa.Table, Tally]:
    """Read one file to its end. Raises BadFile if any part of it can't be read.

    The rows are handed over only after the last byte, because gzip's checksum
    comes last: until then, nothing in the file is known to be right.
    """
    source_file = relative_source_path(file_path, root)
    tally = Tally(files_read=1)
    rows: list[dict[str, Any]] = []
    number = 0

    def drop(reason: str) -> None:
        tally.dropped[reason] += 1
        if reason in ("broken_json", "not_an_object"):
            tally.dropped_lines.append(
                {"file": source_file, "line": number, "reason": reason})

    try:
        # gzip reads a file of 0 bytes without an error.
        if file_path.stat().st_size == 0:
            raise BadFile("empty, 0 bytes")

        with gzip.open(file_path, "rb") as handle:
            for number, line in enumerate(handle, start=1):
                tally.records_read += 1
                text = line.decode("utf-8")

                try:
                    obj = json.loads(text)
                except (ValueError, RecursionError):
                    drop("broken_json")
                    continue

                if not isinstance(obj, dict):
                    drop("not_an_object")
                    continue

                started = measurement_time(obj)
                if started is None:
                    drop("unreadable_time")
                elif not start_at <= started <= end_at:
                    drop("outside_window")
                elif obj.get("probe_cc") != probe_cc:
                    drop("other_country")
                else:
                    row = build_row(obj, source_file, started)
                    rows.append(row)
                    tally.rows_by_test[row["test_name"] or "(none)"] += 1
                    for column in TEXT_COLUMNS:
                        if not isinstance(obj.get(column), (str, type(None))):
                            tally.stored_as_json[column] += 1

        if number == 0:
            raise BadFile("empty, no lines inside")

        table = pa.Table.from_pylist(rows, schema=SCHEMA)
    except gzip.BadGzipFile as exc:
        raise BadFile(f"not gzip, or damaged: {exc}") from exc
    except EOFError as exc:
        raise BadFile(f"cut short: {exc}") from exc
    except zlib.error as exc:
        raise BadFile(f"damaged: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise BadFile(f"line {number} isn't UTF-8: {exc}") from exc
    except UnicodeEncodeError as exc:
        raise BadFile(f"line {number} holds text that can't be stored: {exc}") from exc
    except (pa.ArrowException, OverflowError) as exc:
        raise BadFile(f"holds a value that can't be stored: {exc}") from exc
    except OSError as exc:
        raise BadFile(f"can't be read: {exc}") from exc
    except BadFile:
        raise
    except Exception as exc:
        # Not a known kind of damage, so possibly a mistake in this script: stop.
        raise IngestError(
            f"{source_file}, line {number}: {type(exc).__name__}: {exc}") from exc

    tally.records_kept = len(rows)
    return table, tally


# ---------------------------------------------------------------------------
# WORKER
# ---------------------------------------------------------------------------
def open_writer(path: Path) -> pq.ParquetWriter:
    return pq.ParquetWriter(
        path,
        SCHEMA,
        compression="snappy",
        use_dictionary=True,
        write_statistics=True,
    )


def process_batch(
    files: list[Path],
    batch_id: int,
    root: Path,
    shard_dir: Path,
    start_at: datetime,
    end_at: datetime,
    probe_cc: str,
    row_chunk_size: int,
) -> tuple[Path | None, Tally]:
    """Read a batch of files into one shard. An error while writing stops the run."""
    tally = Tally()
    shard_path = shard_dir / f"shard_{batch_id:05d}.parquet"
    waiting: list[pa.Table] = []

    with open_writer(shard_path) as writer:
        for file_path in files:
            try:
                table, file_tally = read_file(
                    file_path, root, start_at, end_at, probe_cc)
            except BadFile as exc:
                tally.bad_files.append({
                    "file": relative_source_path(file_path, root),
                    "reason": str(exc),
                })
                continue

            tally.add(file_tally)
            waiting.append(table)
            if sum(t.num_rows for t in waiting) >= row_chunk_size:
                joined = pa.concat_tables(waiting)
                full = joined.num_rows - joined.num_rows % row_chunk_size
                writer.write_table(joined.slice(0, full), row_group_size=row_chunk_size)
                waiting = [joined.slice(full)]

        rest = pa.concat_tables(waiting) if waiting else SCHEMA.empty_table()
        if rest.num_rows:
            writer.write_table(rest, row_group_size=row_chunk_size)

    if tally.records_kept == 0:
        return None, tally

    print(f"shard {batch_id:05d}: {tally.records_kept:,} rows")
    return shard_path, tally


def run_batches(jobs: list[dict[str, Any]], workers: int) -> list[tuple[Path | None, Tally]]:
    if workers == 1:
        return [process_batch(**job) for job in jobs]

    # "spawn" is what Windows always does. Linux's default copies a process that
    # already has pyarrow threads, which can hang.
    spawn = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(max_workers=workers, mp_context=spawn) as executor:
        futures = [executor.submit(process_batch, **job) for job in jobs]
        try:
            return [future.result() for future in as_completed(futures)]
        except BaseException:
            # Don't read the remaining files for a run that has already failed.
            executor.shutdown(wait=True, cancel_futures=True)
            raise


# ---------------------------------------------------------------------------
# FINAL MERGE
# ---------------------------------------------------------------------------
def merge_final(shards: list[Path], final_out: Path, batch_size: int) -> None:
    with open_writer(final_out) as writer:
        for shard in sorted(shards):
            with pq.ParquetFile(shard) as parquet_file:
                for batch in parquet_file.iter_batches(batch_size=batch_size):
                    writer.write_table(
                        pa.Table.from_batches([batch], schema=SCHEMA))
            # Makes room: the old output is still on the disk at this point.
            shard.unlink()


# ---------------------------------------------------------------------------
# REPORT
# ---------------------------------------------------------------------------
def print_summary(tally: Tally) -> None:
    lines = [
        ("files read", tally.files_read),
        ("records read", tally.records_read),
        ("records kept", tally.records_kept),
        *((f"left out: {text}", tally.dropped[reason])
          for reason, text in DROP_REASONS.items()),
        *((f"stored as JSON text: {column}", tally.stored_as_json[column])
          for column in TEXT_COLUMNS
          if column in ("input", "failure") or tally.stored_as_json[column]),
        *((f"rows: {test}", count)
          for test, count in sorted(tally.rows_by_test.items())),
        ("bad files, none of their rows kept", len(tally.bad_files)),
    ]
    width = max(len(name) for name, _ in lines)
    print("")
    for name, count in lines:
        print(f"{name:<{width}}  {count:>12,}")

    if tally.dropped_lines:
        print("\nLines left out because they aren't a record:")
        for item in tally.dropped_lines:
            print(f"  {item['file']}, line {item['line']}: {DROP_REASONS[item['reason']]}")


def list_bad_files(tally: Tally) -> str:
    return "\n".join(f"  {item['file']}: {item['reason']}" for item in tally.bad_files)


# ---------------------------------------------------------------------------
# THE RUN
# ---------------------------------------------------------------------------
def run_ingest(
    root: Path,
    out_file: Path,
    start_date: str = DEFAULT_START_DATE,
    end_date: str = DEFAULT_END_DATE,
    probe_cc: str = DEFAULT_PROBE_CC,
    workers: int = 1,
    batch_size: int | None = None,
    row_chunk_size: int = DEFAULT_ROW_CHUNK_SIZE,
    allow_bad_files: bool = False,
    clean: bool = False,
) -> dict[str, Any]:
    """Read every file under root into out_file. Returns the manifest.

    Raises, and leaves the old out_file and manifest as they were, if any file is
    bad (unless allow_bad_files), if nothing was kept, or on any other error.
    """
    started_at = datetime.now(timezone.utc)
    root = Path(root).resolve()
    final_out = Path(out_file).resolve()
    manifest_out = manifest_path(final_out)
    shard_dir = final_out.parent / "_shards"

    start_at = parse_time(start_date)
    end_at = parse_time(end_date)
    if start_at is None or end_at is None:
        raise ValueError("Invalid --start-date or --end-date")

    # The end date counts as a whole day.
    end_at = end_at.replace(hour=23, minute=59, second=59, microsecond=999999)
    probe_cc = probe_cc.upper()

    if not root.is_dir():
        raise FileNotFoundError(f"Input folder doesn't exist: {root}")
    files = find_input_files(root)
    if not files:
        raise FileNotFoundError(f"No .jsonl.gz files found under {root}")

    workers = max(1, workers)
    batch_size = batch_size or max(100, len(files) // (workers * 10) or 1)
    batches = [files[i: i + batch_size]
               for i in range(0, len(files), batch_size)]

    print("Local OONI ingest")
    print(f"root: {root}")
    print(f"out: {final_out}")
    print(f"probe_cc: {probe_cc}")
    print(f"date range: {start_date} to {end_date}")
    print(f"files: {len(files):,}")
    print(f"workers: {workers}")
    print(f"batches: {len(batches):,}")
    print(f"row chunk size: {row_chunk_size:,}")

    shard_dir.mkdir(parents=True, exist_ok=True)
    if clean:
        for shard in shard_dir.rglob("shard_*.parquet"):
            shard.unlink()

    # A new folder for each run, so a shard left by an earlier run can't be merged.
    run_dir = Path(tempfile.mkdtemp(prefix="run_", dir=shard_dir))
    new_parquet = partial_path(final_out)
    new_manifest = partial_path(manifest_out)
    try:
        results = run_batches(
            [
                {
                    "files": batch,
                    "batch_id": batch_id,
                    "root": root,
                    "shard_dir": run_dir,
                    "start_at": start_at,
                    "end_at": end_at,
                    "probe_cc": probe_cc,
                    "row_chunk_size": row_chunk_size,
                }
                for batch_id, batch in enumerate(batches)
            ],
            workers,
        )

        tally = Tally()
        for _, batch_tally in results:
            tally.add(batch_tally)
        tally.dropped_lines.sort(key=lambda item: (item["file"], item["line"]))
        tally.bad_files.sort(key=lambda item: item["file"])
        print_summary(tally)

        if tally.bad_files and not allow_bad_files:
            raise IngestError(
                f"{len(tally.bad_files)} bad file(s); nothing was replaced:\n"
                f"{list_bad_files(tally)}\n"
                "Download them again and re-run, or go on without them with "
                "--allow-bad-files."
            )
        if tally.bad_files:
            print(f"\nBad files, left out as asked:\n{list_bad_files(tally)}")

        # Each file and each record has to be accounted for.
        if tally.files_read + len(tally.bad_files) != len(files):
            raise IngestError(
                f"{len(files):,} files found, but {tally.files_read:,} read and "
                f"{len(tally.bad_files):,} bad")
        if tally.records_kept + tally.dropped.total() != tally.records_read:
            raise IngestError(
                f"{tally.records_read:,} records read, but {tally.records_kept:,} kept "
                f"and {tally.dropped.total():,} left out")
        if tally.records_kept == 0:
            raise IngestError(
                "No rows were extracted. Check root, date range, and probe_cc.")

        merge_final([shard for shard, _ in results if shard],
                    new_parquet, row_chunk_size)

        with pq.ParquetFile(new_parquet) as parquet_file:
            written = parquet_file.metadata.num_rows
        if written != tally.records_kept:
            raise IngestError(
                f"{tally.records_kept:,} records kept, but the new file has {written:,} rows")

        manifest = {
            "parquet_file": final_out.name,
            "parquet_sha256": file_sha256(new_parquet),
            "parquet_bytes": new_parquet.stat().st_size,
            "parquet_rows": written,
            "files_read": tally.files_read,
            "records_read": tally.records_read,
            "records_kept": tally.records_kept,
            "records_left_out": {reason: tally.dropped[reason] for reason in DROP_REASONS},
            "values_stored_as_json_text": {
                column: tally.stored_as_json[column] for column in TEXT_COLUMNS},
            "rows_by_test_name": dict(sorted(tally.rows_by_test.items())),
            "lines_that_are_not_records": tally.dropped_lines,
            "bad_files": tally.bad_files,
            "start_date": start_date,
            "end_date": end_date,
            "probe_cc": probe_cc,
            "root": str(root),
            "started_at": started_at.isoformat(),
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "reader_sha256": file_sha256(Path(__file__)),
            "pyarrow_version": pa.__version__,
        }
        # Written before the first rename, so a full disk can't stop the run between
        # the two. If the second rename fails all the same, the manifest no longer
        # matches the Parquet file, and the load step refuses the pair.
        new_manifest.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

        os.replace(new_parquet, final_out)
        os.replace(new_manifest, manifest_out)
    finally:
        new_parquet.unlink(missing_ok=True)
        new_manifest.unlink(missing_ok=True)
        shutil.rmtree(run_dir, ignore_errors=True)

    print("")
    print(f"final parquet: {final_out}")
    print(f"manifest: {manifest_out}")
    print(f"rows: {written:,}")
    return manifest


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Build canonical OONI measurement Parquet locally."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=DEFAULT_ROOT,
        help="The folder that holds the hour folders 00 to 23. The path below it "
             "is part of each measurement ID.",
    )
    parser.add_argument("--out-file", type=Path, default=DEFAULT_FINAL_OUT)
    parser.add_argument("--start-date", default=DEFAULT_START_DATE)
    parser.add_argument("--end-date", default=DEFAULT_END_DATE)
    parser.add_argument("--probe-cc", default=DEFAULT_PROBE_CC)
    parser.add_argument("--workers", type=int, default=NUM_WORKERS)
    parser.add_argument("--batch-size", type=int, default=None)
    parser.add_argument(
        "--row-chunk-size",
        type=int,
        default=DEFAULT_ROW_CHUNK_SIZE,
        help="Rows in each Parquet row group, at most.",
    )
    parser.add_argument(
        "--clean",
        action="store_true",
        help="Delete shard files left by earlier runs before processing. Not while "
             "another run is going.",
    )
    parser.add_argument(
        "--allow-bad-files",
        action="store_true",
        help="Go on without files that can't be read in full. None of their rows are "
             "kept, and the manifest lists them.",
    )
    return parser


def main() -> None:
    args = build_parser().parse_args()
    try:
        run_ingest(**vars(args))
    except IngestError as exc:
        raise SystemExit(f"\nFAILED: {exc}") from exc


if __name__ == "__main__":
    main()
