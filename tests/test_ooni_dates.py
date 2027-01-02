"""One place for the period of the OONI data: start_date and end_date in Bruin/pipeline.yml.

Code that can't read that file (the dashboard, a PowerShell script, a sample .env)
keeps its own copy. These tests fail when a copy differs, or when a new one appears.
Page text isn't checked: docs/03-development/adding-newer-ooni-data.md lists it.
"""

import ast
import re
import sys
from datetime import date
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "streamlit")]

from ooni_file_list import read_file_list, released_files  # noqa: E402


def text(path):
    return (ROOT / path).read_text(encoding="utf-8")


VARIABLES = yaml.safe_load(text("Bruin/pipeline.yml"))["variables"]
PERIOD = (VARIABLES["start_date"]["default"], VARIABLES["end_date"]["default"])


def dashboard_config():
    """The dictionary in config.py, without importing it: an environment variable or
    .env can change the imported value."""
    for node in ast.parse(text("streamlit/core/config.py")).body:
        if isinstance(node, ast.Assign) and node.targets[0].id == "DEFAULTS":
            dashboard = ast.literal_eval(node.value)["dashboard"]
            return dashboard["default_start"], dashboard["default_end"]
    raise AssertionError("DEFAULTS not found")


def dashboard_constants():
    from core.constants import OONI_FIRST_DAY, OONI_LAST_DAY
    return OONI_FIRST_DAY.isoformat(), OONI_LAST_DAY.isoformat()


def observatory():
    dashboard = yaml.safe_load(text("Bruin/config/observatory.yml"))["dashboard"]
    return str(dashboard["default_start"]), str(dashboard["default_end"])


def reader():
    import local_ingest_ooni
    return local_ingest_ooni.DEFAULT_START_DATE, local_ingest_ooni.DEFAULT_END_DATE


def found(path, start, end):
    return lambda: (re.search(start, text(path), re.M).group(1),
                    re.search(end, text(path), re.M).group(1))


def released():
    entries = released_files(read_file_list())
    return str(entries[0]["first_day"]), str(entries[-1]["last_day"])


COPIES = {
    "streamlit/core/config.py": dashboard_config,
    "streamlit/core/constants.py": dashboard_constants,
    "Bruin/config/observatory.yml": observatory,
    "scripts/local_ingest_ooni.py": reader,
    "scripts/download_ooni.ps1": found(
        "scripts/download_ooni.ps1",
        r'^\s*\[string\]\$StartDate\s*=\s*"(.*?)"', r'^\s*\[string\]\$EndDate\s*=\s*"(.*?)"'),
    ".env.example": found(".env.example", r"^DEFAULT_START=(\S+)", r"^DEFAULT_END=(\S+)"),
    "README.md, bash": found(
        "README.md", r'^export DEFAULT_START="(.*?)"', r'^export DEFAULT_END="(.*?)"'),
    "README.md, PowerShell": found(
        "README.md", r'^\$env:DEFAULT_START = "(.*?)"', r'^\$env:DEFAULT_END = "(.*?)"'),
    # Released files without the new end_date would lose the new days in marts.dim_dates.
    "Bruin/config/ooni_files.json, released files": released,
}


@pytest.mark.parametrize("place", COPIES)
def test_every_copy_has_the_dates_of_the_pipeline(place):
    assert COPIES[place]() == PERIOD


def test_dim_dates_takes_its_range_from_the_pipeline():
    sql = text("Bruin/assets/marts/dims/dim_dates.sql")
    assert re.findall(r"DATE '(.*?)'", sql) == ["{{ var.start_date }}", "{{ var.end_date }}"]


def test_dim_dates_has_every_day_of_the_range_once():
    from bigquery_on_duckdb import need_duckdb_and_sqlglot, to_duckdb
    need_duckdb_and_sqlglot()
    import duckdb
    body = text("Bruin/assets/marts/dims/dim_dates.sql").split("@bruin */")[1]
    spine = re.search(r"WITH date_spine AS \((.*?)\n\)\n", body, re.S).group(1)
    days = [row[0] for row in duckdb.sql(to_duckdb(spine)).fetchall()]  # January to March 2024
    days = [day.date() if hasattr(day, "date") else day for day in days]
    assert (len(days), min(days), max(days)) == (91, date(2024, 1, 1), date(2024, 3, 31))
    assert len(set(days)) == 91


def test_the_last_day_is_not_written_anywhere_else_in_code():
    """Lumen's rows are made up, and their period isn't OONI's."""
    allowed = {"Bruin/pipeline.yml", "Bruin/config/observatory.yml", "Bruin/config/ooni_files.json",
               "streamlit/core/config.py", "scripts/local_ingest_ooni.py", "scripts/download_ooni.ps1",
               "Bruin/assets/ingest/lumen_raw.py", "scripts/lumen_parquet.py"}
    last = date.fromisoformat(PERIOD[1])
    written = re.compile(rf"{last}|date\({last.year}, ?0?{last.month}, ?0?{last.day}\)|{last:%Y%m%d}")
    places = {
        path.relative_to(ROOT).as_posix()
        for folder in ("Bruin", "scripts", "streamlit")
        for kind in ("*.py", "*.sql", "*.yml", "*.json", "*.ps1")
        for path in (ROOT / folder).rglob(kind)
        if "data" not in path.relative_to(ROOT).parts[:2]
        and written.search(re.sub(r"(?m)^\s*(--|#).*$", "", path.read_text(encoding="utf-8")))
    }
    prose = {path for path in places if path.endswith("_probe_version_accuracy.sql")}  # a past check
    assert places - prose <= allowed | {"streamlit/core/constants.py"}


# ---------------------------------------------------------------------------
# THE DOWNLOAD SCRIPT, as text: PowerShell isn't on every machine
# ---------------------------------------------------------------------------
SCRIPT = text("scripts/download_ooni.ps1")
CODE = re.sub(r"(?m)^\s*#.*$", "", SCRIPT)


def test_download_script_takes_its_folder_and_dates_as_parameters():
    parameters = re.search(r"^param\((.*?)^\)", SCRIPT, re.S | re.M).group(1)
    for name in ("BaseDir", "StartDate", "EndDate"):
        assert re.search(rf"\[string\]\${name}\s*=", parameters)
        assert not re.search(rf"^\${name}\s*=", CODE, re.M)


@pytest.mark.parametrize("switch, folder", [
    ("IncludeFacebookMessenger", "facebookmessenger"), ("IncludeWebConnectivity", "webconnectivity")])
def test_two_tests_are_off_unless_a_switch_asks_for_them(switch, folder):
    assert re.search(rf"\[switch\]\${switch}\b(?!\s*=)", CODE)
    assert CODE.count(folder) == 1
    assert f'if (${switch}) {{ $Tests += "{folder}" }}' in CODE


def test_download_script_warns_twice_about_an_end_date_that_is_too_late():
    assert "$completeFrom = $lastDay.AddDays($UploadGraceDays + 1)" in CODE
    assert "$tooEarly = [datetime]::UtcNow.Date -lt $completeFrom" in CODE
    before, after = CODE.split("while ($current -le $end)")
    assert all("if ($tooEarly) { Write-TooEarly }" in part for part in (before, after))


def test_download_script_sets_no_aws_setting():
    assert "AWS_" not in SCRIPT and "aws configure" not in SCRIPT
