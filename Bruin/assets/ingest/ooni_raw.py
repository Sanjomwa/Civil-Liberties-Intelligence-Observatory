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

materialization:
  type: table
  strategy: create+replace
@bruin"""

from __future__ import annotations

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

START_DATE = "2023-06-01"
END_DATE = "2025-06-30"
PROBE_CC = "KE"


def materialize() -> pd.DataFrame:
    manifest = run_ingest(
        root=ROOT,
        out_file=OUT_FILE,
        start_date=START_DATE,
        end_date=END_DATE,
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
