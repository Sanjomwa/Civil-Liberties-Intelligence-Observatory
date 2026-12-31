"""TD-192 (2026-12-31): the public pages after audit phase 2b.

Offline. The pages run on stub tables through the real services: only
services.marts.run_query is replaced, by a fake that reads the BETWEEN dates
from the SQL and filters a full table, as BigQuery would. So a test of a date
range covers the page, the service and the query together.
"""
import base64
import json
import logging
import re
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
STREAMLIT_DIR = REPO_ROOT / "streamlit"
PAGES = STREAMLIT_DIR / "pages"
ASN_MART_SQL = REPO_ROOT / "Bruin/assets/reporting/asn_behavior_profile_mart.sql"
SIGNALS_SQL = REPO_ROOT / "Bruin/assets/features/protocol_daily_signals.sql"
sys.path.insert(0, str(STREAMLIT_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

AppTest = pytest.importorskip("streamlit.testing.v1").AppTest
import components.trust  # noqa: E402
import services.bq  # noqa: E402
import services.marts  # noqa: E402
from components.charts import percent_axis  # noqa: E402
from components.status import DATA_UNAVAILABLE, NO_DATA_FOR_DATES  # noqa: E402
from core.filters import START_AFTER_END  # noqa: E402
from core.theme import protocol_color  # noqa: E402
from services.bq import DataUnavailable  # noqa: E402
from test_asn_failed_requests import _frame as _asn_frame, _row as _asn_row  # noqa: E402
from test_protocol_page_range import _row as _regime_row  # noqa: E402

FIRST, LAST = date(2023, 6, 1), date(2025, 6, 30)
BUILT = pd.Timestamp("2026-12-31 10:00:00", tz="UTC")
ALL_PAGES = sorted(path.stem for path in PAGES.glob("*.py"))
DATA_PAGES = [
    "asn_behavioral_intelligence",
    "national_stress_observatory",
    "protocol_intelligence",
    "welcome",
]
DATE_PAGES = DATA_PAGES[1:]
TITLES = {
    "asn_behavioral_intelligence": "Network Measurement Profiles (ASN)",
    "national_stress_observatory": "Weekly Signal by App",
    "protocol_intelligence": "Protocol Intelligence",
    "welcome": "CLIO",
}


# --------------------------------------------------------------------------
# Stub tables
# --------------------------------------------------------------------------

# Signal had weeks in which every test was set aside.
SIGNAL_MISSING = pd.to_datetime([
    "2023-11-11", "2023-11-18", "2023-11-25", "2023-12-09", "2023-12-16",
    "2023-12-23", "2023-12-30", "2024-01-06", "2024-01-13", "2024-01-20",
])


def _weekly_table():
    rows = []
    for app in ("signal", "telegram"):
        for week in pd.date_range("2023-05-27", "2025-06-28", freq="7D"):
            if app == "signal" and week in SIGNAL_MISSING:
                continue
            peak = app == "telegram" and week == pd.Timestamp("2024-11-16")
            failed, tests = (562, 747) if peak else (1, 100)
            blocked, checks = (84, 20735) if peak else (2, 1000)
            rows.append({
                "week_start_date": week,
                "test_name": app,
                "anomalous_count": failed,
                "anomalous_total_scored": tests,
                "blocked_count": blocked,
                "blocked_total_observations": checks,
                "anomalous_rate": failed / tests,
                "anomalous_zscore_12w": 0.0,
                "anomalous_sparse_baseline_flag": False,
                "anomalous_low_sample_flag": False,
                "blocked_rate": blocked / checks,
                "blocked_zscore_12w": 0.0,
                "blocked_sparse_baseline_flag": False,
                "blocked_low_sample_flag": False,
                "feature_version": "f1",
                "computed_at": BUILT,
            })
    return pd.DataFrame(rows)


def _monthly_table():
    return pd.DataFrame([
        {
            "month_date": month,
            "test_name": "telegram",
            "protocol": "http",
            "total_experiment_results": 100,
            "blocking_signal_count": 7,
            "dns_blocking_events": 0,
            "tcp_blocking_events": 0,
            "tls_blocking_events": 0,
            "http_blocking_events": 7,
            "high_confidence_events": 7,
            "medium_confidence_events": 0,
            "low_confidence_events": 0,
            "blocking_signal_rate": 0.07,
            "protocol_interference_intensity": 0.0,
            "extracted_at": BUILT - pd.Timedelta(days=15),
        }
        for month in pd.date_range("2023-06-01", "2025-06-01", freq="MS")
    ])


def _regime_table():
    rows = []
    for day in pd.date_range(FIRST, LAST):
        rows.append(_regime_row(day, "tcp", "NO_BLOCKING_STATE_MEASURABLE", None))
        rows.append(_regime_row(day, "http", "NORMAL_RANGE", 0.0))
    return pd.DataFrame(rows)


# By the date column that the query filters on; the network table has none.
# The tables aren't named here: the check-coverage page would then count this
# file as a check of each table, and these are stubs.
TABLES = {
    "week_start_date": _weekly_table(),
    "month_date": _monthly_table(),
    "date_key": _regime_table(),
    None: _asn_frame(),
}


def _date_column(sql):
    match = re.search(r"WHERE (\w+) BETWEEN DATE\(", sql)
    return match and match.group(1)


def _fake_query(sql):
    date_column = _date_column(sql)
    frame = TABLES[date_column]
    if date_column is None:
        return frame.copy()
    first, last = re.findall(r"DATE\('(\d{4}-\d\d-\d\d)'\)", sql)
    return frame[frame[date_column].between(first, last)].reset_index(drop=True)


def _clear_caches():
    for name in (
        "get_asn_behavior", "get_ooni_weekly_signals",
        "get_protocol_blocking_summary", "get_protocol_regimes",
    ):
        getattr(services.marts, name).clear()
    services.bq.run_query.clear()


@pytest.fixture(autouse=True)
def _no_cache_between_tests():
    _clear_caches()
    yield
    _clear_caches()


def _open(page, start=None, end=None, query=_fake_query, choose=None):
    """Run a page; return it with the CSV downloads it offered, by slug."""
    files = {}
    _clear_caches()

    def keep(df, title, slug, key, **options):
        files[slug] = {"df": df.copy(), "title": title, **options}

    at = AppTest.from_file(str(PAGES / f"{page}.py"), default_timeout=60)
    if start:
        at.session_state["start_date"] = start
        at.session_state["end_date"] = end
    with patch.object(services.marts, "run_query", side_effect=query), \
         patch.object(components.trust, "csv_download_button", side_effect=keep):
        at.run()
        if choose:
            at.selectbox(key="weekly_signal_protocol").set_value(choose).run()
    assert not at.exception
    return at, files


def _texts(at):
    """Everything on the page that is words."""
    kinds = ("title", "markdown", "caption", "warning", "info", "error",
             "subheader")
    return [element.value for kind in kinds for element in getattr(at, kind)]


def _numbers(values):
    if isinstance(values, dict):  # Plotly's base64-encoded numeric array
        return np.frombuffer(
            base64.b64decode(values["bdata"]), dtype=np.dtype(values["dtype"])
        ).tolist()
    return values


def _figure(at, index=0):
    return json.loads(at.get("plotly_chart")[index].proto.spec)


# --------------------------------------------------------------------------
# Weeks and months that the dates touch
# --------------------------------------------------------------------------

@pytest.mark.parametrize("start, end, weeks, first_day, last_day, note", [
    (date(2024, 11, 18), date(2024, 11, 22), 1, "2024-11-16", "2024-11-22",
     "**This chart covers 16 November 2024 – 22 November 2024, not only the "
     "dates you chose.**"),
    (date(2024, 11, 1), date(2024, 11, 4), 2, "2024-10-26", "2024-11-08",
     "**This chart covers 26 October 2024 – 8 November 2024, not only the "
     "dates you chose.**"),
    (date(2024, 11, 2), date(2024, 11, 29), 4, "2024-11-02", "2024-11-29", None),
    (FIRST, FIRST, 1, "2023-06-01", "2023-06-02",
     "**This chart covers 1 June 2023 – 2 June 2023, not only the dates you "
     "chose.**"),
    (FIRST, LAST, 110, "2023-06-01", "2025-06-30", None),
])
def test_weekly_page_shows_every_week_the_dates_touch(
    start, end, weeks, first_day, last_day, note
):
    at, files = _open("national_stress_observatory", start, end)
    file = files["weekly_signal_telegram"]
    assert len(file["df"]) == weeks
    assert file["range_text"] == f"{first_day} to {last_day}"
    assert str(file["df"]["first_day"].iloc[0]) == first_day
    assert str(file["df"]["last_day"].iloc[-1]) == last_day
    notes = [text for text in _texts(at) if text.startswith("**This chart covers")]
    assert notes == ([note] if note else [])
    word = "week" if weeks == 1 else "weeks"
    assert any(
        text.startswith(f"Of {weeks} {word} shown for telegram, 0 are marked")
        for text in _texts(at)
    )


@pytest.mark.parametrize("start, end, months, period, note", [
    (date(2024, 11, 18), date(2024, 11, 22), 1, "01 Nov 2024 – 30 Nov 2024",
     "**This panel covers 1 November 2024 – 30 November 2024, not only the "
     "dates you chose.** Its table is kept by month."),
    (date(2024, 11, 1), date(2024, 11, 4), 1, "01 Nov 2024 – 30 Nov 2024",
     "**This panel covers 1 November 2024 – 30 November 2024, not only the "
     "dates you chose.** Its table is kept by month."),
    (date(2024, 11, 2), date(2024, 11, 29), 1, "01 Nov 2024 – 30 Nov 2024",
     "**This panel covers 1 November 2024 – 30 November 2024, not only the "
     "dates you chose.** Its table is kept by month."),
    (FIRST, FIRST, 1, "01 Jun 2023 – 30 Jun 2023",
     "**This panel covers 1 June 2023 – 30 June 2023, not only the dates you "
     "chose.** Its table is kept by month."),
    (FIRST, LAST, 25, "01 Jun 2023 – 30 Jun 2025", None),
])
def test_per_app_panel_shows_every_month_the_dates_touch(
    start, end, months, period, note
):
    at, files = _open("protocol_intelligence", start, end)
    file = next(f for f in files.values() if "test_name" in f["df"].columns)
    assert file["df"]["blocking_signal_count"].sum() == 7 * months
    assert file["range_text"] == period
    notes = [text for text in _texts(at) if "**This panel covers" in text]
    assert notes == ([note] if note else [])


@pytest.mark.parametrize("start, end", [
    (date(2025, 7, 1), date(2025, 7, 31)),
    (date(2023, 5, 27), date(2023, 5, 31)),
])
@pytest.mark.parametrize("page", DATE_PAGES)
def test_dates_outside_the_data_give_the_no_data_message(page, start, end):
    # Both ranges lie in a week or month next to the data, without data.
    at, _ = _open(page, start, end)
    shown = _texts(at)
    assert shown.count(NO_DATA_FOR_DATES) == 1
    assert DATA_UNAVAILABLE not in shown
    assert TITLES[page] in at.title[0].value


# --------------------------------------------------------------------------
# The weekly chart
# --------------------------------------------------------------------------

def test_line_breaks_at_missing_weeks_and_a_lone_week_is_a_dot():
    at, _ = _open(
        "national_stress_observatory", date(2023, 10, 1), date(2024, 2, 29),
        choose="signal",
    )
    lines = [t for t in _figure(at)["data"] if t["mode"] == "lines+markers"]
    assert len(lines) == 2
    for line in lines:
        weeks = [str(x)[:10] for x in line["x"]]
        values = dict(zip(weeks, _numbers(line["y"])))
        dots = dict(zip(weeks, _numbers(line["marker"]["size"])))
        assert line["connectgaps"] is False
        # Every Saturday has a place, also the ten without a value.
        assert len(weeks) == 22
        missing = [w for w, v in values.items() if v is None or v != v]
        assert missing == [f"{week:%Y-%m-%d}" for week in SIGNAL_MISSING]
        # 2 December 2023 has no neighbours: a line alone would hide it.
        assert [week for week, size in dots.items() if size] == ["2023-12-02"]


def test_hover_gives_the_real_days_and_the_counts():
    at, files = _open("national_stress_observatory")
    top, bottom = [
        t for t in _figure(at)["data"] if t["mode"] == "lines+markers"
    ]
    assert (
        "16–22 November 2024: 75.23%, 562 of 747 tests" in top["customdata"]
    )
    assert (
        "16–22 November 2024: 0.41%, 84 of 20,735 checks" in bottom["customdata"]
    )
    for trace in (top, bottom):
        assert trace["customdata"][0].startswith("1–2 June 2023: ")
        assert trace["customdata"][-1].startswith("28–30 June 2025: ")
        assert trace["hovertemplate"].startswith("%{customdata}")
    table = files["weekly_signal_telegram"]["df"]
    week = table[table["week_start_date"] == date(2024, 11, 16)].iloc[0]
    assert list(week[[
        "anomalous_count", "anomalous_total_scored",
        "blocked_count", "blocked_total_observations",
    ]]) == [562, 747, 84, 20735]


@pytest.mark.parametrize("power", range(-6, 0))
@pytest.mark.parametrize("step", [1, 2, 5])
def test_axis_labels_never_repeat(step, power):
    """Gridlines are 1, 2 or 5 times a power of ten apart; Plotly picks the
    first format whose range holds that distance."""
    distance = step * 10.0 ** power
    for noise in (1 - 1e-9, 1 + 1e-9):
        formats = [
            stop["value"] for stop in percent_axis()["tickformatstops"]
            if (stop["dtickrange"][0] or 0) <= distance * noise
            and (stop["dtickrange"][1] is None
                 or distance * noise <= stop["dtickrange"][1])
        ]
        assert formats, distance
        labels = [format(i * distance, formats[0]) for i in range(11)]
        assert len(set(labels)) == 11, labels


# --------------------------------------------------------------------------
# The date boxes
# --------------------------------------------------------------------------

def _boxes(at):
    return (
        at.date_input(key="start_date_box").value,
        at.date_input(key="end_date_box").value,
    )


def test_every_date_change_works_and_reaches_the_query():
    asked = []

    def query(sql):
        asked.append(re.findall(r"DATE\('(\d{4}-\d\d-\d\d)'\)", sql))
        return _fake_query(sql)

    with patch.object(services.marts, "run_query", side_effect=query):
        at = AppTest.from_file(str(PAGES / "welcome.py"), default_timeout=60).run()
        for month in (1, 2, 3, 4):
            chosen = date(2024, month, 1)
            at.date_input(key="start_date_box").set_value(chosen).run()
            assert _boxes(at) == (chosen, LAST)
            assert asked[-1] == [f"{chosen}", f"{LAST}"]
            chosen = date(2025, month, 1)
            at.date_input(key="end_date_box").set_value(chosen).run()
            assert _boxes(at)[1] == chosen
            at.date_input(key="end_date_box").set_value(LAST).run()
    assert not at.exception


def _two_kinds_of_page():
    # A small app: AppTest can't follow st.navigation from page to page.
    import streamlit as st
    from core.filters import render_sidebar

    page = st.radio("page", ["dates 1", "dates 2", "no dates"], key="page")
    render_sidebar(show_date_filter=page != "no dates")


def test_dates_survive_a_visit_to_other_pages():
    at = AppTest.from_function(_two_kinds_of_page).run()
    chosen = (date(2024, 6, 1), date(2024, 7, 31))
    at.date_input(key="start_date_box").set_value(chosen[0]).run()
    at.date_input(key="end_date_box").set_value(chosen[1]).run()
    for page in ("dates 2", "dates 1", "no dates"):
        at.radio(key="page").set_value(page).run()
        assert len(at.date_input) == (0 if page == "no dates" else 2)
    # A second run without the boxes: Streamlit has now dropped their state.
    at.run()
    at.radio(key="page").set_value("dates 1").run()
    assert _boxes(at) == chosen
    at.date_input(key="start_date_box").set_value(date(2024, 6, 15)).run()
    assert _boxes(at) == (date(2024, 6, 15), chosen[1])
    assert not at.exception


@pytest.mark.parametrize("page", DATE_PAGES)
def test_start_after_end_is_said_and_nothing_is_asked(page):
    def query(sql):
        raise AssertionError("no query for a reversed range")

    at, _ = _open(page, date(2025, 1, 2), date(2025, 1, 1), query=query)
    shown = _texts(at)
    assert shown.count(START_AFTER_END) == 1
    assert START_AFTER_END == "The start date is after the end date."
    assert NO_DATA_FOR_DATES not in shown and DATA_UNAVAILABLE not in shown
    assert TITLES[page] in at.title[0].value


# --------------------------------------------------------------------------
# Failed queries
# --------------------------------------------------------------------------

SECRET = "Access Denied: secret_column in private-project.dataset"


class _Client:
    """BigQuery's client: fails while `broken`, and counts the questions."""

    def __init__(self, broken=True):
        self.broken, self.asked = broken, 0

    def query(self, sql):
        self.asked += 1
        self.sql = sql
        return self

    def to_dataframe(self):
        if self.broken:
            raise RuntimeError(SECRET)
        return _fake_query(self.sql)


def _open_with_client(page, client):
    at = AppTest.from_file(str(PAGES / f"{page}.py"), default_timeout=60)
    with patch.object(services.bq, "get_client", return_value=client):
        return at.run()


def _assert_failure_page(at, page):
    assert not at.exception
    shown = _texts(at)
    assert shown.count(DATA_UNAVAILABLE) == 1
    assert DATA_UNAVAILABLE == (
        "The data can't be loaded right now. Please try again in a few minutes."
    )
    assert TITLES[page] in at.title[0].value
    everything = "\n".join(shown)
    for leak in ("secret", "Access Denied", "missing required", "SELECT",
                 "RuntimeError", "No OONI data", "available."):
        assert leak not in everything, leak


@pytest.mark.parametrize("page", DATA_PAGES)
def test_failed_query_shows_one_sentence_and_logs_the_rest(page, caplog):
    with caplog.at_level(logging.ERROR):
        at = _open_with_client(page, _Client())
    _assert_failure_page(at, page)
    assert SECRET in caplog.text
    assert "SELECT" in caplog.text


@pytest.mark.parametrize("page", DATA_PAGES)
def test_a_failure_is_not_remembered_and_a_success_is(page):
    client = _Client()
    _open_with_client(page, client)
    failed = client.asked
    assert failed >= 1

    client.broken = False
    at = _open_with_client(page, client)
    assert not at.exception
    assert DATA_UNAVAILABLE not in _texts(at)
    answered = client.asked
    assert answered > failed

    # Another visitor, while BigQuery is down: the kept answer still serves.
    client.broken = True
    at = _open_with_client(page, client)
    assert DATA_UNAVAILABLE not in _texts(at)
    assert client.asked == answered


def test_answers_are_kept_for_an_hour():
    for name in ("services/bq.py", "services/marts.py"):
        source = (STREAMLIT_DIR / name).read_text()
        kept = re.findall(r"@st\.cache_data\(ttl=([^,)]+)", source)
        assert kept and set(kept) == {"3600"}, name


@pytest.mark.parametrize("page, column, change", [
    (page, column, change)
    for page, column in [
        ("asn_behavioral_intelligence", "display_asn"),
        ("national_stress_observatory", "test_name"),
        ("protocol_intelligence", "protocol"),
        ("welcome", "protocol"),
    ]
    for change in ("missing", "null")
])
def test_broken_contract_counts_as_a_failure(page, column, change, caplog):
    def query(sql):
        frame = _fake_query(sql)
        if change == "missing":
            return frame.drop(columns=column)
        frame[column] = frame[column].astype("object")
        frame.loc[0, column] = None
        return frame

    with caplog.at_level(logging.ERROR):
        at, _ = _open(page, query=query)
    _assert_failure_page(at, page)
    problem = next(
        record.getMessage().removeprefix("Broken data contract: ")
        for record in caplog.records
        if record.getMessage().startswith("Broken data contract: ")
    )
    assert column in problem
    assert problem not in "\n".join(_texts(at))


def test_only_the_second_query_of_the_protocol_page_fails():
    def query(sql):
        if _date_column(sql) == "month_date":
            raise DataUnavailable
        return _fake_query(sql)

    at, _ = _open("protocol_intelligence", query=query)
    shown = _texts(at)
    assert shown.count(DATA_UNAVAILABLE) == 1
    assert NO_DATA_FOR_DATES not in shown
    assert any(m.label.startswith("Shift days") for m in at.metric)


# --------------------------------------------------------------------------
# The network table's two new columns
# --------------------------------------------------------------------------

def _cte(name):
    text = ASN_MART_SQL.read_text().split("@bruin */", 1)[1]
    text = re.sub(r"--[^\n]*", "", text)
    return re.search(rf"\n{name} AS \(\n(.*?)\n\)", text, re.S).group(1)


def _run_cte(name):
    """The mart's own SELECT, over rows of every family and one TCP row."""
    sql = _cte(name).replace("{{ var.iso2 }}", "KE")
    sql = re.sub(r"`[^`]*\.protocol_daily_signals`", "signals", sql)
    sql = re.sub(r"\bIF\(", "IIF(", sql)
    rows = [
        ("1", "dns", "dns", 50, 400), ("1", "dns", "messaging", 3, 100),
        ("1", "tls", "circumvention", 4, 100), ("1", "http", None, 1, 10),
        ("1", "tcp", "messaging", 99, 999),
        ("2", "tls", "messaging", 6, 100), ("3", "dns", "dns", 0, 20),
    ]
    with sqlite3.connect(":memory:") as db:
        db.row_factory = sqlite3.Row
        db.create_function(
            "SAFE_DIVIDE", 2, lambda a, b: a / b if a is not None and b else None
        )
        db.execute(
            "CREATE TABLE signals (asn, protocol, test_family, "
            "blocking_signal_events, observation_count, "
            "country DEFAULT 'KE', measurement_date DEFAULT '2024-01-01')"
        )
        db.executemany(
            "INSERT INTO signals (asn, protocol, test_family, "
            "blocking_signal_events, observation_count) VALUES (?,?,?,?,?)", rows
        )
        return [dict(row) for row in db.execute(sql)]


def test_the_two_parts_add_up_on_every_network():
    networks = {row["asn"]: row for row in _run_cte("asn_rate_evidence")}
    parts = {
        asn: (
            row["blocking_signals_dnscheck"],
            row["blocking_signals_app_tests"],
            row["blocking_signals_non_tcp"],
        )
        for asn, row in networks.items()
    }
    assert parts == {"1": (50, 8, 58), "2": (0, 6, 6), "3": (0, 0, 0)}


def test_the_country_figures_cover_every_non_tcp_row():
    (country,) = _run_cte("country_rate")
    assert country["country_blocking_signals_dnscheck"] == 50
    assert country["country_blocking_signals_non_tcp"] == 64


def test_the_mart_passes_the_columns_on_and_checks_the_sum():
    header, body = ASN_MART_SQL.read_text().split("@bruin */", 1)
    for column in (
        "blocking_signals_dnscheck", "blocking_signals_app_tests",
        "country_blocking_signals_dnscheck", "country_blocking_signals_non_tcp",
    ):
        assert f"- name: {column}\n" in header
    rated = _cte("rated")
    for column in ("blocking_signals_dnscheck", "blocking_signals_app_tests"):
        assert re.search(rf"COALESCE\(e\.{column}, 0\)\s+AS {column}\b", rated)
    assert "c.country_blocking_signals_dnscheck" in rated
    assert "c.country_blocking_signals_non_tcp" in rated
    assert "LEFT JOIN asn_rate_evidence e\n        ON s.asn = e.asn" in rated
    assert "- name: blocking_signal_parts_add_up\n" in header
    assert "IS DISTINCT FROM blocking_signals_non_tcp" in header


def test_dnscheck_is_the_only_test_in_the_family_dns():
    families = re.findall(
        r"WHEN LOWER\(test_name\) IN \(([^)]*)\) THEN '(\w+)'",
        SIGNALS_SQL.read_text(),
    )
    assert [tests for tests, family in families if family == "dns"] == ["'dnscheck'"]


# --------------------------------------------------------------------------
# The network page and its file
# --------------------------------------------------------------------------

def _network(**values):
    """Captions and metrics of the page for one network with these values."""
    frame = pd.DataFrame([_asn_row("64500", **values)])
    at, _ = _open("asn_behavioral_intelligence", query=lambda sql: frame)
    return "\n".join(c.value for c in at.caption), {
        m.label: m.value for m in at.metric
    }


def test_the_page_says_where_a_rate_comes_from():
    most = "**Most of this figure comes from the DNS resolver test.**"
    captions, _ = _network(
        observations_non_tcp=9972, observed_days_non_tcp=73,
        blocking_signals_non_tcp=1490, blocking_signals_dnscheck=1490,
        blocking_signals_app_tests=0, score_band="HIGH",
    )
    assert (
        "From 9,972 observations on 73 days. Of 1,490 blocking signals, 1,490 "
        "come from OONI's test of DNS resolvers (dnscheck) and 0 from app "
        f"tests. {most} It says little about whether apps worked on this "
        "network."
    ) in captions
    assert "79% of Kenya's blocking signals come from that test." in captions

    half, _ = _network(
        blocking_signals_non_tcp=10, blocking_signals_dnscheck=5,
        blocking_signals_app_tests=5,
    )
    assert most not in half
    more, _ = _network(
        blocking_signals_non_tcp=11, blocking_signals_dnscheck=6,
        blocking_signals_app_tests=5,
    )
    assert most in more
    none, _ = _network(
        blocking_signals_non_tcp=0, blocking_signals_dnscheck=0,
        blocking_signals_app_tests=0,
    )
    assert most not in none


def test_a_network_without_enough_tests_shows_words_and_not_zero():
    not_enough = "Not enough tests to say"
    _, metrics = _network(
        score_band="INSUFFICIENT_EVIDENCE", blocking_signal_rate_per_1000=0.0,
        rate_vs_kenya=0.0,
    )
    assert metrics["Blocking signals per 1,000 observations (experimental)"] == not_enough
    assert metrics["Compared with Kenya"] == not_enough

    at, files = _open("asn_behavioral_intelligence")
    for table in (at.dataframe[0].value, files["asn_measurement_table"]["df"]):
        row = table[table["display_asn"] == "AS64504"].iloc[0]
        assert row["blocking_signal_rate_per_1000"] == not_enough
        assert row["rate_vs_kenya"] == not_enough


def test_padded_rates_sort_by_size():
    frame = pd.DataFrame([
        _asn_row("1", blocking_signal_rate_per_1000=9.5),
        _asn_row("2", blocking_signal_rate_per_1000=149.42),
        _asn_row("3", blocking_signal_rate_per_1000=37.0),
        _asn_row("4", score_band="INSUFFICIENT_EVIDENCE"),
    ])
    at, _ = _open("asn_behavioral_intelligence", query=lambda sql: frame)
    table = at.dataframe[0].value.sort_values("blocking_signal_rate_per_1000")
    assert list(table["display_asn"]) == ["AS1", "AS3", "AS2", "AS4"]


def test_first_lines_of_the_asn_file():
    _, files = _open("asn_behavioral_intelligence")
    file = files["asn_measurement_table"]
    text = components.trust.csv_with_attribution(
        file["df"], file["title"], file["snapshot_at"], file["range_text"],
        file["notes"],
    ).decode("utf-8")
    lines = text.split("\n")
    assert lines[:3] == [
        "# CLIO ASN measurement table (lifetime, June 2023 – June 2025)",
        "# Experimental, not validated. Do not use these figures to name or "
        "accuse a network operator.",
        "# Blocking signals only. Most failures are timeouts and are not "
        "counted as blocking signals.",
    ]
    header = next(line for line in lines if not line.startswith("#")).split(",")
    for column in (
        "observations_non_tcp", "blocking_signals_non_tcp", "observed_days_non_tcp",
    ):
        assert column in header
    assert "network_class" not in header
    rates = file["df"]["blocking_signal_rate_per_1000"]
    assert set(rates) == {"1.00", "Not enough tests to say"}


def test_network_class_is_gone_from_the_page_and_the_service():
    for path in (
        PAGES / "asn_behavioral_intelligence.py", STREAMLIT_DIR / "services/marts.py",
    ):
        assert "network_class" not in path.read_text()


# --------------------------------------------------------------------------
# Other behaviour and wording
# --------------------------------------------------------------------------

def test_state_chart_has_the_badges_colours():
    at, _ = _open("protocol_intelligence", date(2024, 11, 1), date(2024, 11, 4))
    colours = {
        trace["name"]: trace["marker"]["color"]
        for index in range(len(at.get("plotly_chart")))
        for trace in _figure(at, index)["data"]
        if trace["type"] == "bar" and trace["name"] == "NORMAL_RANGE"
    }
    assert colours == {"NORMAL_RANGE": protocol_color("NORMAL_RANGE")}


def test_peak_with_no_rise_has_no_date():
    at, _ = _open("protocol_intelligence", date(2024, 11, 1), date(2024, 11, 4))
    assert "No rise above the usual level in this range." in _texts(at)
    dates = [m.value for m in at.metric if m.label.startswith("Peak stress date")]
    assert dates == ["—"]


@pytest.mark.parametrize("page", ALL_PAGES)
def test_old_claims_are_gone_from_every_page(page):
    text = (PAGES / f"{page}.py").read_text()
    if page.startswith("methodology"):
        # The correction itself quotes the old claims; nothing else may.
        entry = text[text.index("Descriptions corrected after an audit"):]
        text = text.replace(entry[:entry.index("\n")], "")
    text = re.sub(r'"\s*\n\s*f?"', "", text)  # strings split over lines
    for old in (
        "every endpoint", "0.8%", "labelled as such", "render time",
        "at monthly grain", "traces 100%", "real at that network",
        "Data refreshed", "data-spine", "Protocol-days covered",
        "on {COUNTRY} networks",
    ):
        assert old not in text, old


@pytest.mark.parametrize("page", ALL_PAGES)
def test_last_line_says_when_the_measurements_end(page):
    at, _ = _open(page)
    footer = [text for text in _texts(at) if "Data attribution:" in text]
    assert len(footer) == 1
    assert "Measurements end on 30 June 2025." in footer[0]
    assert ("Tables built: " in footer[0]) == (page in DATA_PAGES)
    if page == "protocol_intelligence":
        assert "Tables built: 2026-12-16 and 2026-12-20." in footer[0]


def test_weeks_run_from_saturday():
    from core.periods import week_start

    for offset in range(7):
        assert week_start(date(2024, 11, 16) + timedelta(days=offset)) == date(
            2024, 11, 16
        )
