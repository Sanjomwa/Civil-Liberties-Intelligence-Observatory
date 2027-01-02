# Adding newer OONI data

How to add newer months beside the OONI files in use. Newer data are loaded into a private dataset, reviewed, and only then added to the live tables. The file in use is never rebuilt or replaced.

The steps are in order, and each says what to check before the next one. The example adds July to September 2025. Run the commands from the repository root, with the packages of `Bruin/requirements.txt`, `pyyaml` and `pytest` installed and a Google Cloud sign-in.

```bash
export GOOGLE_CLOUD_PROJECT=<project>
NEW=/tmp/ooni-2025q3          # a folder outside the repository, for this period only
DATASET=ooni_2025q3           # a private dataset, for this period only
mkdir -p $NEW/out
```

## 1. Download

```powershell
./scripts/download_ooni.ps1 -BaseDir /tmp/ooni-2025q3/raw -StartDate 2025-07-01 -EndDate 2025-09-30
```

- The start date is the day after the last day in `Bruin/config/ooni_files.json`.
- Choose an end date at least 15 days ago. The script also reads the 14 upload days after it, because some tests are uploaded late, and warns if those days aren't over.
- Web Connectivity and Facebook Messenger are off. Leave them off: CLIO has no checked rules for them.

**Before the next step:** the script ends with `Done.`, and shows no warning about the end date. If it lists failed days, run it again; it skips what it has.

## 2. Make the Parquet file

```bash
python scripts/local_ingest_ooni.py --root $NEW/raw --out-file $NEW/out/ooni_2025q3.parquet \
    --start-date 2025-07-01 --end-date 2025-09-30
```

**Before the next step:** the run names no bad files, and `ooni_2025q3.manifest.json` stands beside the Parquet file. Don't use `--allow-bad-files`: the load refuses such a file.

## 3. Look at what is in it

```bash
python Bruin/scripts/private_build/private_ooni.py look $NEW/out/ooni_2025q3.parquet
```

It prints counts only. Exit code 1 means that something needs a decision:

- **A test version CLIO doesn't know.** Without a row in `Bruin/assets/marts/dims/dim_ooni_probe_version_accuracy.sql`, a check stops the rebuild. Look up OONI's rule for that version, and add the row with its source.
- **A test CLIO doesn't know.** It has no rules. Stop here and decide on that first.
- **A month without rows.** Find out whether OONI has none or the download missed it. A month without rows for a test also stops a check.
- **Rows that need the receive-time lookup.** Step 4.

## 4. Add to the receive-time lookup

```bash
python scripts/fetch_ooni_receive_times.py --parquet $NEW/out/ooni_2025q3.parquet --dry-run
python scripts/fetch_ooni_receive_times.py --parquet $NEW/out/ooni_2025q3.parquet
```

It asks OONI's API once for each report, at most once a second, and adds rows to `Bruin/assets/reference/ooni_measurement_uid_band_lookup.csv`. It never changes a row that is there. It can be stopped and started again.

**Before the next step:** exit code 0, or you know why some rows stay undecided. `git diff` shows added lines only.

## 5. Add the file to the list

```bash
python Bruin/assets/load/ooni_to_gcs.py --describe $NEW/out/ooni_2025q3.parquet
```

Add the entry it prints to the end of `Bruin/config/ooni_files.json`. It says `"released": false`. Leave it so.

**Before the next step:** `pytest -q tests/test_ooni_file_list.py tests/test_ooni_dates.py` passes. An overlap or a gap between two periods stops everything that reads the list.

## 6. Load and build privately

```bash
python Bruin/scripts/private_build/private_ooni.py create --dataset $DATASET
python Bruin/assets/load/ooni_to_gcs.py --target private --dataset $DATASET \
    --file <object name from the entry> --local-dir $NEW/out
python Bruin/scripts/private_build/private_ooni.py build --dataset $DATASET --dry-run
python Bruin/scripts/private_build/private_ooni.py build --dataset $DATASET --max-gib <cap>
```

- The dataset can be read by the project's owners only. The script refuses any other.
- The load puts the file in the bucket under its final name, so the live load doesn't upload it again.
- Steps 3 and 4 may have changed a reference table. The live copy doesn't have the change yet, so add `--own-copy int.ooni_measurement_uid_band_lookup` or `--own-copy marts.dim_ooni_probe_version_accuracy` to both build commands. The build then uses the file in the repository.

**Before the next step:** the build ends with exit code 0. Exit code 1 means it stopped, or that at least one check would stop a rebuild; the screen names the check and counts its rows.

## 7. Review

The maintainer reviews the private tables and decides whether the period is released. Nothing below is done before that.

## 8. Prepare the release

In one change:

1. Set `"released": true` in the entry.
2. Move `end_date` in `Bruin/pipeline.yml`.
3. Run `pytest -q tests/test_ooni_dates.py`. It names every copy that has to follow: the dashboard's two files, `observatory.yml`, `.env.example`, the README, the reader and the download script.
4. Update the page text. No test covers it. Find the sentences with:

   ```bash
   git grep -nE "June? 2025|2025-06-30" -- streamlit README.md Bruin/assets Bruin/scripts tests
   ```

   Read each one: a new last day isn't always enough, because some also give a figure for the old period. Some tests hold a date of the page text as well.
5. Run the whole suite, and regenerate the check-coverage page.

If the hosted dashboard has its own `DEFAULT_END`, it changes after step 9.

## 9. Load live

```bash
export OONI_LOAD_TARGET=live TARGET_ENV=staging
python Bruin/scripts/safe_run/safe_materialize.py --dry-run \
    Bruin/assets/load/ooni_to_gcs.py \
    Bruin/assets/marts/dims/dim_dates.sql \
    Bruin/assets/marts/dims/dim_ooni_probe_version_accuracy.sql \
    Bruin/assets/reference/ooni_measurement_uid_band_lookup.asset.yml
```

Look at the price, then run it again without `--dry-run`. All four go in one call, so that the new days, versions and lookup rows are there when the tables are built. Don't pass the period with `--var`: the value isn't kept, so the next run would go back to the old one.

The load attaches every file in the list and compares the rows with the list's sum.

**Afterwards:** the staleness check is green, and the agreement check passes (`Bruin/scripts/agreement_check/ooni_agreement_check.py`, ADR-0013). Then open each dashboard page. Delete the private dataset when it is no longer needed.

## Going back

| When | What to do |
|---|---|
| Up to step 7 | Nothing live has changed. Take the entry out of the list and delete the private dataset. Rows added to the lookup can stay. The file in the bucket is read by nothing. |
| The live load stopped before the switch | The message says what is wrong. The table still reads the old files. |
| The row count was wrong after the switch | The message holds the statement that points the table back. Run it, then look for the cause. |
| After the rebuild | Undo the change of step 8 and run step 9 again. The list then holds the old files only, and every table is built from them again. This costs as much as the load. |

## What it costs

| What | Measured or estimated |
|---|---|
| Download | about 30 seconds for each day (measured in a trial) |
| Disk | the Parquet file is about 3.7 times the size of the download (measured in a trial); both have to fit |
| Lookup | about one second for each report |
| Private build | roughly 15 GiB billed for each GB of Parquet (estimated with dry runs); `--dry-run` gives the figure |
| Live rebuild | 299 GiB with today's data (dry run, an upper bound); about 640 GiB with data to the end of 2026 (estimate) |

BigQuery charges for bytes read, so each live rebuild reads every period again, not only the new one. Adding several months at once costs less than adding them one by one.
