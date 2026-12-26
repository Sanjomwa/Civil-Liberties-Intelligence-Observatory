---
name: clio-verify
description: Run CLIO's checks on uncommitted changes before reporting. Covers lint, country codes, tests, Bruin validation, priced rebuilds and dashboard pages. Use once at the end of any session that changed files.
---

# Verify a CLIO change

Look at what changed (`git status --short`, `git diff --stat`), then run the parts that apply, in order. Fix what this session broke and re-run only that check. Report anything that was already failing; don't fix it.

## 1. Always

- `ruff check .`
- `python Bruin/scripts/country_literal_check/check_country_literals.py`
- `pytest -q`, once

CI runs these three on a push. If `llm_report_writer/` changed, also run `pytest -q llm_report_writer/tests`, which neither CI nor plain `pytest` collects.

**If you added tests, or changed code that tests cover:** passing isn't enough. In a temporary copy outside the repository, break each main rule on purpose and see whether a test fails. For SQL, include a join that drops or duplicates rows. Add a test for every break that nothing catches, or say why it doesn't matter.

## 2. If anything under `Bruin/assets/` changed, or a test that names an asset table

- `bruin validate` on the pipeline in `Bruin/`. A new check that reads a new column fails until the rebuild, so run it again afterwards.
- `python Bruin/scripts/check_coverage/render_coverage.py`, and keep what it regenerates

## 3. If the prompt asks for a rebuild

1. Record the numbers the prompt compares, before the rebuild.
2. Price it: `python Bruin/scripts/safe_run/safe_materialize.py --dry-run <asset file path>`, and `bq query --dry_run` for the changed query. The wrapper's own estimate can be too low, so use the higher figure.
3. Above the prompt's cap, or with no cap given: stop and report the estimate.
4. Run the same command without `--dry-run`. Never use a bare `bruin run`.
5. If the wrapper prints the agreement-check reminder, run that check.
6. Compare after with before. Explain every difference, or say that you can't.

## 4. If anything under `streamlit/` changed

- Render each changed page with `streamlit.testing.v1.AppTest` and confirm there is no exception.
- Look at the page in a browser at about 1,280 pixels wide, tables included: nothing cut off.
- Read the new text as a reader would: each number says what it counts and what it leaves out, no operator named as responsible, no experimental figure called validated.
- If the page's table was rebuilt, render it once against live data and quote the figures shown.

## 5. If docs, `CLAUDE.md` or the decision log changed

- Every file path and command named in the new text exists.
- No private material (see "Public repository docs policy" in `CLAUDE.md`).

## Report

| Check | Result | Note |
|---|---|---|

One row for each check, including those that didn't apply and why. Give the counts (tests passed and skipped, assets validated, bytes billed). Never write "all checks pass" in place of the table.
