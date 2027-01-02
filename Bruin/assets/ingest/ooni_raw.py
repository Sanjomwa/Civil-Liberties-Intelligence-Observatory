"""@bruin
name: raw.ooni_conflict_measurements
type: python
image: python:3.12
connection: duckdb-parquet

tags:
  - raw_dev
  - dataset_ooni

description: |
  Lands raw OONI measurements as reprocessable Parquet, with a manifest beside it.
  This asset preserves raw test_keys and raw measurement JSON. It does not
  derive final censorship flags during ingestion.
  The reading itself is done by scripts/local_ingest_ooni.py. The run fails, and
  leaves the old Parquet and manifest in place, if any input file can't be read
  in full.
  The period is start_date to end_date in Bruin/pipeline.yml, or the run's own
  --var. For a file with newer months only, use the reader directly: a --var
  applies to every asset of a run (docs/03-development/adding-newer-ooni-data.md).

materialization:
  type: table
  strategy: create+replace
@bruin"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

# Repo root, computed from this file's location (TD-134/TD-153 pattern)
PROJECT_ROOT = Path(__file__).resolve().parents[3]

# One reader for the command line and for this asset (TD-191). Bruin puts the repo
# root on the path, not scripts/.
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

from local_ingest_ooni import run_ingest  # noqa: E402

ROOT = PROJECT_ROOT / "data/dev/ooni/ooni-kenya-censorship"
OUT_FILE = PROJECT_ROOT / "data/dev/ooni/ooni_measurements.parquet"

PROBE_CC = "KE"


def period() -> tuple[str, str]:
    """start_date and end_date of Bruin/pipeline.yml, or of the run's own --var.

    Bruin hands both over in BRUIN_VARS. Never guessed: without them, nothing is read.
    """
    variables = json.loads(os.getenv("BRUIN_VARS") or "{}")
    missing = [name for name in ("start_date", "end_date") if not variables.get(name)]
    if missing:
        raise RuntimeError(
            f"BRUIN_VARS has no {' and no '.join(missing)}. Run this asset through Bruin, "
            "or run scripts/local_ingest_ooni.py with --start-date and --end-date.")
    return variables["start_date"], variables["end_date"]


def materialize() -> pd.DataFrame:
    start_date, end_date = period()
    manifest = run_ingest(
        root=ROOT,
        out_file=OUT_FILE,
        start_date=start_date,
        end_date=end_date,
        probe_cc=PROBE_CC,
        workers=1,
    )

    return pd.DataFrame(
        [
            {
                "status": "success",
                "probe_cc": PROBE_CC,
                "source_dir": str(ROOT),
                "output_file": str(OUT_FILE),
                "rows_written": manifest["parquet_rows"],
                "extracted_at": datetime.now(timezone.utc),
            }
        ]
    )
