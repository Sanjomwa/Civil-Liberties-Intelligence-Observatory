"""The receive-time lookup grows by new rows only, and keeps nothing else of OONI's
answer (scripts/fetch_ooni_receive_times.py, ADR-0018).

Offline: a stand-in answers for OONI, and its clock doesn't wait. Every ID is invented.
"""

import csv
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import fetch_ooni_receive_times as fetch  # noqa: E402
from local_ingest_ooni import SCHEMA  # noqa: E402

HOUR = datetime(2025, 7, 1, 11, tzinfo=timezone.utc)
SOURCE = r"11\XX\signal\2025070111_XX_signal.n0.0.jsonl.gz"
IN_BAND = HOUR + timedelta(minutes=90)
SECRET = "SECRET_RESULT"
OLD_ROWS = [["old", "", "20240101000000.000001_XX_tor_1", "2026-11-23 10:10:18.207447", "200", "MATCHED"]]


def result(report_id, input_, uid):
    """As OONI answers, with everything that must not be kept."""
    return {"report_id": report_id, "input": input_, "measurement_uid": uid,
            "scores": {"blocking_general": SECRET}, "anomaly": SECRET, "confirmed": SECRET,
            "failure": SECRET}


class Ooni:
    """Answers by report_id. An answer is a list of pages, a status, or an error."""

    pages_at = fetch.API

    def __init__(self, answers):
        self.answers, self.now, self.sent = answers, 0.0, []

    def get(self, url, params=None, timeout=None):
        self.sent.append((self.now, url, params))
        if params:
            report, page = params["report_id"], 0
        else:
            report, page = re.fullmatch(r".*/next/(\w+)/(\d+)", url).groups()
        answer = self.answers[report]
        if isinstance(answer, list) and answer and callable(answer[0]):
            answer = answer.pop(0)()  # one answer after another
        if isinstance(answer, Exception):
            raise answer
        response = requests.Response()
        response.status_code = answer if isinstance(answer, int) else 200
        if not isinstance(answer, int):
            pages, page = answer, int(page)
            more = page + 1 < len(pages)
            body = {"results": pages[page], "metadata": {
                "next_url": f"{self.pages_at}next/{report}/{page + 1}" if more else None}}
            response.json = lambda: body
        return response

    def sleep(self, seconds):
        self.now += seconds

    def api(self):
        return fetch.Api(get=self.get, clock=lambda: self.now, sleep=self.sleep)


@pytest.fixture
def case(tmp_path):
    lookup = tmp_path / "lookup.csv"
    with open(lookup, "w", newline="") as handle:
        csv.writer(handle, lineterminator="\n").writerows([fetch.COLUMNS, *OLD_ROWS])

    def run(rows, answers=None, dry_run=False):
        pq.write_table(pa.Table.from_pylist(
            [{"measurement_start_time": IN_BAND, "source_file": SOURCE, **row} for row in rows],
            schema=SCHEMA), tmp_path / "new.parquet")
        before = lookup.read_bytes()
        ooni = Ooni(answers or {})
        code = fetch.run(tmp_path / "new.parquet", lookup, dry_run, ooni.api())
        after = lookup.read_bytes()
        assert after.startswith(before), "an existing row changed"
        added = list(csv.DictReader(after[len(before):].decode().splitlines(), fetch.COLUMNS))
        return code, added, ooni
    return run


def test_only_band_rows_that_are_not_in_the_lookup_are_asked_for(case, capsys):
    code, added, ooni = case(
        [{"report_id": "A"}, {"report_id": "old"},
         {"report_id": "B", "measurement_start_time": HOUR}],
        {"A": [[result("A", None, "20250701113000.000001_XX_signal_1")]]})
    assert code == 0
    assert [params for _, _, params in ooni.sent] == [{"report_id": "A"}]
    assert [(r["report_id"], r["input"], r["measurement_uid"], r["http_status"], r["match_state"])
            for r in added] == [("A", "", "20250701113000.000001_XX_signal_1", "200", "MATCHED")]
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{6}", added[0]["retrieved_at"])
    assert "rows added: 1" in capsys.readouterr().out


def test_nothing_of_the_answer_but_the_uid_is_kept_or_shown(case, tmp_path, capsys):
    case([{"report_id": "A"}], {"A": [[result("A", None, "20250701113000.000001_XX_signal_1")]]})
    shown = capsys.readouterr()
    for text in (shown.out, shown.err, (tmp_path / "lookup.csv").read_text()):
        assert SECRET not in text


def test_match_states(case):
    """One request for a report with several inputs, and every page is read."""
    rows = [{"report_id": "A", "input": name} for name in ("one", "two", "none", "twice", "twice")]
    code, added, ooni = case(rows, {"A": [
        [result("A", "one", "u1"), result("A", "two", "u2")],
        [result("A", "two", "u3"), result("A", "twice", "u4"), result("A", "elsewhere", "u5")]]})
    assert {r["input"]: (r["match_state"], r["measurement_uid"]) for r in added} == {
        "one": ("MATCHED", "u1"),
        "two": ("MULTIPLE_RESULTS", ""),    # two results
        "twice": ("MULTIPLE_RESULTS", ""),  # two rows in the file
        "none": ("NO_RESULT", "")}
    assert len(ooni.sent) == 2
    assert code == 1  # three stay undecided


def test_at_most_one_request_a_second_and_one_retry(case):
    good = [[result("B", None, "u")]]
    code, added, ooni = case(
        [{"report_id": "A"}, {"report_id": "B"}, {"report_id": "C"}],
        {"A": 500, "B": [lambda: requests.ConnectionError(SECRET), lambda: good],
         "C": [[result("C", None, "u")]]})
    times = [time for time, _, _ in ooni.sent]
    assert len(times) == 5  # A twice, B twice, C once
    assert all(later - earlier >= 1 for earlier, later in zip(times, times[1:]))
    assert [r["report_id"] for r in added] == ["B", "C"]
    assert code == 1


def test_a_failed_request_leaves_no_row_so_the_next_run_asks_again(case):
    assert case([{"report_id": "A"}], {"A": 404})[:2] == (1, [])
    code, added, _ = case([{"report_id": "A"}], {"A": [[result("A", None, "u")]]})
    assert (code, len(added)) == (0, 1)
    code, added, ooni = case([{"report_id": "A"}])
    assert (code, added, ooni.sent) == (0, [], [])


@pytest.mark.parametrize("page", [
    [{"report_id": "A", "input": None}], [result("A", None, "")], [result("A", None, None)]])
def test_an_answer_without_a_uid_is_a_failure(case, page):
    assert case([{"report_id": "A"}], {"A": [page]})[:2] == (1, [])


def test_a_next_page_outside_ooni_is_not_followed(case, monkeypatch):
    monkeypatch.setattr(Ooni, "pages_at", "https://api.ooni.org.example/")
    answers = {"A": [[result("A", "x", "u")], [result("A", None, "u")]]}
    code, added, ooni = case([{"report_id": "A"}], answers)
    assert (code, added) == (1, [])
    assert {url for _, url, _ in ooni.sent} == {fetch.URL}


def test_dry_run_counts_and_asks_nothing(case, capsys):
    rows = [{"report_id": "A"}, {"report_id": None}, {"report_id": "B", "source_file": "x"}]
    code, added, ooni = case(rows, dry_run=True)
    assert (code, added, ooni.sent) == (1, [], [])
    out = capsys.readouterr().out
    assert "to look up: 1" in out and "without an archive hour: 1" in out
    assert "can't be looked up: 1" in out


@pytest.mark.parametrize("text, message", [
    ("report_id,input\n", "doesn't have the columns"),
    (",".join(fetch.COLUMNS) + "\nold,,u,t,200,MATCHED", "doesn't end with a line break")])
def test_a_lookup_that_is_not_as_expected_stops(tmp_path, text, message):
    (tmp_path / "lookup.csv").write_text(text)
    with pytest.raises(ValueError, match=message):
        fetch.read_lookup(tmp_path / "lookup.csv")


def test_the_lookup_in_the_repository_can_be_read_and_added_to():
    assert len(fetch.read_lookup(fetch.LOOKUP)) >= 2813


def test_the_band_is_the_one_of_the_sql():
    """The CASE of int.ooni_receive_time.sql, run on rows at every limit."""
    from bigquery_on_duckdb import body, connect, need_duckdb_and_sqlglot, to_duckdb
    need_duckdb_and_sqlglot()
    sql = body("intermediate/int.ooni_receive_time.sql")
    assert fetch.ARCHIVE_HOUR.pattern in sql
    case_sql = re.search(r"CASE\s+-- OONI's exact rule.*?END AS date_rule_state", sql, re.S).group(0)
    con = connect()
    con.execute("CREATE TABLE joined (bucket_start TIMESTAMPTZ, measurement_start_time TIMESTAMPTZ, "
                "uid_receive_time TIMESTAMPTZ, uid_delta_seconds DOUBLE)")
    second, year = timedelta(seconds=1), timedelta(seconds=31536000)
    limits = [HOUR - year, HOUR + fetch.HOUR - year, HOUR, HOUR + fetch.HOUR, HOUR + 2 * fetch.HOUR]
    starts = [limit + n * second for limit in limits for n in (-1, 0, 1)]
    con.executemany("INSERT INTO joined VALUES (?, ?, NULL, NULL)", [(HOUR, s) for s in starts])
    states = con.execute(to_duckdb(f"SELECT measurement_start_time, {case_sql} FROM joined")).fetchall()
    assert len(states) == len(starts)
    assert {state for _, state in states} == {"GEN_F", "GEN_O", "NEITHER", "UNDETERMINED"}
    for started, state in states:
        assert fetch.in_band(started, HOUR) == (state == "UNDETERMINED"), started
