# CLIO: working rules for this repository

Read this file first. It holds the rules and the facts that are easy to get wrong. Everything else is looked up when needed.

*Rewritten 2026-12-26 from a 43 KB version, which stays in git history (commit `36c9ee3`). The history it carried is in `docs/02-architecture/decision-log.md`.*

## What CLIO is

CLIO (Civil Liberties Intelligence Observatory) turns internet-censorship measurements into cautious, confidence-qualified findings about information controls. Kenya is the current scope, not part of the name. It is a Bruin pipeline on BigQuery (raw → staging → intermediate → features → intelligence → marts → reporting) with a read-only Streamlit dashboard.

- **Data:** OONI, June 2023 to June 2025. It is historical; nothing is ingested on a schedule.
- **Private, not live:** outage records from IODA and Cloudflare Radar (ADR-0021). Never put a row or value from them in this repository, on the dashboard or in a report.
- **Not evidence:** Lumen rows are synthetic (`is_synthetic`) and are kept out of every finding. Google Transparency counts are internal context only.
- **ACLED:** dropped in November 2026. See the rule below.

## Where things are

| Need | Place |
|---|---|
| Why something was decided; the latest state | `docs/02-architecture/decision-log.md`: search it, and read the newest entries |
| Known problems | `docs/02-architecture/technical-debt-inventory.md` |
| Decisions in full | `docs/02-architecture/adr/` |
| Schemas and lineage | `docs/02-architecture/data-modelling.md`, `erd-lineage.md` |
| Tracing a dashboard number to its OONI records | `docs/03-development/trace-a-dashboard-number.md` |
| Coding, testing and writing standards; read them before writing code or docs | `docs/03-development/` |
| Checks to run before reporting | `.claude/skills/clio-verify/SKILL.md` |
| Retired ACLED code, inert | `Archive/acled-pipeline/` |

If something isn't mentioned here, search the decision log before assuming it wasn't done.

## Never

1. **No commits or pushes,** and no commit-message text. Sam reviews and commits by hand; that is deliberate. `.claude/settings.json` blocks the usual commands. Don't look for a way around a block: stop and say so.
2. **Git is read-only.** Nothing that changes the working tree or the index: `stash`, `checkout`, `switch`, `restore`, `reset`, `add` and the like.
3. **No ACLED data in any form.** Don't query, open or process ACLED data, tables, fixtures or values derived from it, and don't write any ACLED-derived number or label into text. Don't restore anything from `Archive/acled-pipeline/`. Leave `[withdrawn]` markers as they are.
4. **No bare `bruin run`.** Materialize only through `Bruin/scripts/safe_run/safe_materialize.py` (ADR-0012).
5. **No edits to frozen files:** `registrations/` is hashed and published.
6. **Nothing private in public files.** See "Public repository docs policy".

## How every session works

- **Do what the prompt asks.** If you notice other work worth doing, list it at the end of your report and leave it alone.
- **A proposed fix is a hypothesis.** Check the actual schema, grain and consumers before writing the change. This has caught a wrong diagnosis many times here.
- **When sources disagree** (code, docs, records, earlier reports), say where.
- **Think independently.** Don't accept another agent's or advisor's claim without checking it against the code. If you disagree, quote both in the report.
- **Testing:** run the `clio-verify` skill once, before reporting, and any check the prompt lists. Beyond that, test what you changed once. Don't benchmark or re-run passing tests unless the prompt asks. For a risky change (a rebuild, a classification change, a migration), check as much as you need to.
- **Docs travel with the fix.** Update the debt inventory, the ADR, the decision log (its index row and its narrative) and, if the order of work changed, the roadmap, in the same change.
- **Edit tracked files with the Edit and Write tools,** not `sed -i`, redirects or a script that writes files. Those edits can't be reviewed or undone the same way, and they bypass the permission rules.
- **If a safeguard flags a message** and the session pauses or switches model, stop and report it. Don't continue on another model.
- **Model and effort:** the prompt names them. If you are a different model, stop and say so before starting. Use an advisor only where the prompt says so.

**The report** goes to `reports.md` at the repo root. It is gitignored scratch: overwrite it, never append. It starts with the model and Claude Code version, and ends with the files you modified and a "What I did not do" line: anything skipped, narrowed or unfinished, and why.

## BigQuery and rebuilds

- **Price first.** Dry-run every query and every cascade, and don't run anything above the prompt's cap. A cap checked afterwards stops nothing. Dry runs ignore cluster pruning, so read them as upper bounds. The exception is a query on an external table, whose dry run can say 0; use `safe_materialize.py`'s measured figure.
- **The raw JSON columns are expensive:** about 30 GiB for each read of those in `stg.ooni_measurements`. Avoid them.
- **`safe_materialize.py` takes asset file paths,** not asset names. It rebuilds everything downstream, runs the staleness check, and clears the 24-hour expiry that Bruin leaves on seed and Python tables. A table loaded with a bare `bruin run` is silently deleted a day later.
- **The staleness check compares timestamps, not contents.** A green run doesn't show that the numbers are right.
- **OONI verdict layer:** if a rebuild touches an asset in `OONI_VERDICT_LAYER_ASSETS` (defined in `safe_materialize.py`), also run the agreement check, `Bruin/scripts/agreement_check/ooni_agreement_check.py` (ADR-0013). Its schedule stays off by decision.
- **No quoted country codes in SQL.** Use `{{ var.iso2 }}` and `{{ var.country }}`.
- **Authentication uses no key files, with two exceptions:** the hosted dashboard's read-only key, kept in Streamlit's secrets (TD-37), and the key that the one-time setup script `infra/setup-gcp.sh` creates. CI uses Workload Identity Federation; a Codespace uses `gcloud auth login` and `gcloud auth application-default login`. `.env` is gitignored and has to be recreated on a fresh clone, with `GOOGLE_CLOUD_PROJECT` and `GCP_PROJECT_ID`.

## Tests

- `pytest -q` runs offline and is what CI runs. Tests that read live tables need `RUN_BIGQUERY_TESTS=1`, cost money and are skipped by default (TD-39), so many offline passes are checks of the SQL text only.
- A change to an asset's `@bruin` header, an added or removed asset, or a test that names an asset table also changes the check-coverage page. The `clio-verify` skill regenerates it; never edit it by hand.
- Test classification logic against a recorded result before changing it.

## Public repository docs policy

This repository is public. Of the numbered `docs/` folders, only `docs/02-architecture/` and `docs/03-development/` belong in it. The other numbered folders (`00`, `01`, `04`, `05`, `06`, `07`) are covered by folder-level rules in `.gitignore`. Check with `git check-ignore -v <path>`: untracked is not the same as ignored. Private notes don't go in this repository, not even in an ignored folder. If a prompt holds private text, don't write it to a file.

This file and the decision log are public too. A pre-commit check (`Bruin/scripts/content_check/`, TD-132) flags sensitive wording in them. It advises; Sam can override it with `--no-verify`. General terms go in `sensitive_terms.yml`; real names and phrases go only in the gitignored `sensitive_terms.local.yml`.

**Page text describes measurements only.** A network is where a probe measured from, not who blocked. Don't name an operator as responsible, and don't call an experimental figure validated. The words beside a number say what it counts and what it leaves out.

## Engineering principles

Understanding before speed. Consistency before local cleverness. No abstraction until two real cases need it. Keep what already works, and say why. Name a file and line for every proposed change. Record significant decisions as ADRs, and keep the reasoning when a decision changes. Don't rebuild a Codespace mid-task: uncommitted work has been lost that way.
