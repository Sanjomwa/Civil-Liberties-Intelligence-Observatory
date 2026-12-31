"""TD-190 (2026-12-24): failed app requests on the network page.

Static checks of the mart's SQL text (v10) and offline checks of the service
and the Network Measurement Profiles page. No BigQuery: stub frames only.
"""
import re
import sqlite3
import subprocess
import sys
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
ASN_MART_SQL = REPO_ROOT / "Bruin/assets/reporting/asn_behavior_profile_mart.sql"
STREAMLIT_DIR = REPO_ROOT / "streamlit"
ASN_PAGE = STREAMLIT_DIR / "pages/asn_behavioral_intelligence.py"
METHODOLOGY = STREAMLIT_DIR / "pages/methodology_statistical_guardrails.py"
sys.path.insert(0, str(STREAMLIT_DIR))

NEW_COLUMNS = [
    "app_requests",
    "app_requests_failed_not_counted",
    "app_requests_failed_share",
    "country_app_requests_failed_share",
    "worst_week_app",
    "worst_week_start_date",
    "worst_week_requests",
    "worst_week_failed_not_counted",
]

BOX_TEXT = (
    "A low figure here doesn't mean a network was free of interference. CLIO "
    "counts a blocking signal only when a test shows a recognised sign, such "
    "as a forged DNS answer or a cut connection. Other failed requests, "
    "mostly timeouts, are not counted, because an outage, a fault at the "
    "service and a block can all look like that. Below you find only the "
    "failed web requests of the Telegram, WhatsApp and Signal tests. Failed "
    "name lookups, connections and TLS handshakes aren't shown on this page."
)

CAPTION_TEXT = (
    "Web requests made by the Telegram, WhatsApp and Signal tests. CLIO "
    "doesn't count these failures as blocking signals and doesn't say what "
    "caused them. The worst week is chosen from weeks, starting on Saturday, "
    "with at least 20 tests of that app. The worst week is the one with the "
    "highest share of failures that weren't counted as blocking signals. "
    "Counted signals play no part in the choice. About 1% of these failures "
    "were probably counted once already, at the TLS layer."
)


def _body():
    """SQL after the @bruin header, comments removed and whitespace collapsed."""
    text = ASN_MART_SQL.read_text().split("@bruin */", 1)[1]
    text = re.sub(r"--[^\n]*", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _header():
    return ASN_MART_SQL.read_text().split("@bruin */", 1)[0]


# --------------------------------------------------------------------------
# The SQL definitions
# --------------------------------------------------------------------------

def test_app_request_definition():
    sql = _body()
    assert (
        "FROM `{{ var.project_id }}.marts.fact_ooni_censorship_signals` "
        "WHERE country = '{{ var.iso2 }}' AND protocol = 'http' "
        "AND test_name IN ('telegram', 'whatsapp', 'signal') "
        "GROUP BY asn, test_name, week_start_date"
    ) in sql
    assert "COALESCE(CAST(probe_asn AS STRING), 'unknown') AS asn" in sql
    assert "- marts.fact_ooni_censorship_signals\n" in _header()


def test_failed_not_counted_and_week_definitions():
    sql = _body()
    assert (
        "COUNTIF( result_state != 'OK' AND is_blocking_signal IS NOT TRUE ) "
        "AS failed_not_counted"
    ) in sql
    assert "DATE_TRUNC(measurement_date, WEEK(SATURDAY)) AS week_start_date" in sql
    # One request is one row, not one test.
    assert "COUNT(*) AS requests, COUNTIF(" in sql


def test_a_counted_failure_is_not_also_uncounted():
    """The mart's own condition, run over a week with both kinds of failure.

    Shaped like the worst week of AS33771: 2,426 requests failed, and 69 of
    them were counted as blocking signals.
    """
    condition = re.search(
        r"COUNTIF\( ([^()]+) \) AS failed_not_counted", _body()
    ).group(1)
    rows = (
        [("OK", False)] * 1207
        + [("BLOCKED", True)] * 69
        + [("UNKNOWN", False)] * 2350
        # Not counted either: no flag, a flag set aside, another failure.
        + [("UNKNOWN", None)] * 3
        + [("BLOCKED", False)] * 2
        + [("DOWN", False)] * 2
    )
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE r (result_state TEXT, is_blocking_signal BOOL)")
        db.executemany("INSERT INTO r VALUES (?, ?)", rows)
        requests, failed, not_counted = db.execute(
            "SELECT COUNT(*), SUM(result_state != 'OK'), "
            f"SUM(CASE WHEN {condition} THEN 1 ELSE 0 END) FROM r"
        ).fetchone()
    assert (requests, failed, not_counted) == (3633, 2426, 2357)


def test_totals_and_joins_keep_one_row_per_network():
    sql = _body()
    assert (
        "app_totals AS ( SELECT asn, SUM(requests) AS app_requests, "
        "SUM(failed_not_counted) AS app_requests_failed_not_counted "
        "FROM app_weeks GROUP BY asn )"
    ) in sql
    assert (
        "w.requests AS worst_week_requests, "
        "w.failed_not_counted AS worst_week_failed_not_counted FROM app_weeks w"
    ) in sql
    # LEFT joins on asn, to CTEs with one row per asn: no network is dropped
    # or duplicated.
    assert (
        "CROSS JOIN country_app_share cs "
        "LEFT JOIN app_totals ar ON b.asn = ar.asn "
        "LEFT JOIN worst_week ww ON b.asn = ww.asn LEFT JOIN"
    ) in sql


def test_worst_week_minimum_and_tie_breaks():
    sql = _body()
    assert "20 AS min_tests_per_app_week" in sql
    assert "COUNT(DISTINCT measurement_id) AS tests" in sql
    assert "WHERE w.tests >= t.min_tests_per_app_week" in sql
    assert (
        "QUALIFY ROW_NUMBER() OVER ( PARTITION BY w.asn ORDER BY "
        "SAFE_DIVIDE(w.failed_not_counted, w.requests) DESC, "
        "w.requests DESC, w.week_start_date ASC, w.test_name ASC ) = 1"
    ) in sql
    assert re.search(
        r"-- TD-190\. Fixed before the values were computed", ASN_MART_SQL.read_text()
    )


def test_shares_and_zero_counts():
    sql = _body()
    assert "COALESCE(ar.app_requests, 0) AS app_requests" in sql
    assert (
        "COALESCE(ar.app_requests_failed_not_counted, 0) "
        "AS app_requests_failed_not_counted"
    ) in sql
    assert (
        "SAFE_DIVIDE( ar.app_requests_failed_not_counted, ar.app_requests ) "
        "AS app_requests_failed_share"
    ) in sql
    assert (
        "SAFE_DIVIDE( SUM(failed_not_counted), SUM(requests) ) "
        "AS country_app_requests_failed_share FROM app_weeks )"
    ) in sql


def test_header_columns_check_and_version():
    header = _header()
    for column in NEW_COLUMNS:
        match = re.search(
            rf"- name: {column}\n    type: \w+\n    description: (.*)\n", header
        )
        assert match, column
        assert len(match.group(1)) <= 900, column
    assert "name: app_request_figures_consistent" in header
    assert "app_requests_failed_not_counted > app_requests" in header
    assert "'asn_behavior_profile_mart_v10' AS reporting_version" in _body()


# --------------------------------------------------------------------------
# The service and the page
# --------------------------------------------------------------------------

st_testing = pytest.importorskip("streamlit.testing.v1")
import components.trust  # noqa: E402
import services.marts  # noqa: E402
from services.bq import DataUnavailable  # noqa: E402

SNAPSHOT = pd.Timestamp("2026-12-24 00:00:00", tz="UTC")


def _row(asn, **values):
    row = {
        "asn": asn,
        "display_asn": f"AS{asn}",
        "dominant_protocol": "tls",
        "blocking_signal_rate_per_1000": 1.0,
        "kenya_blocking_signal_rate_per_1000": 2.0,
        "rate_vs_kenya": 0.5,
        "observations_non_tcp": 5000,
        "blocking_signals_non_tcp": 5,
        "blocking_signals_dnscheck": 2,
        "blocking_signals_app_tests": 3,
        "country_blocking_signals_dnscheck": 9046,
        "country_blocking_signals_non_tcp": 11406,
        "observed_days_non_tcp": 90,
        "evidence_sufficient": True,
        "score_band": "LOW",
        "data_reliability_score": 0.5,
        "app_requests": 227628,
        "app_requests_failed_not_counted": 6858,
        "app_requests_failed_share": 6858 / 227628,
        "country_app_requests_failed_share": 20919 / 932192,
        "worst_week_app": "telegram",
        "worst_week_start_date": pd.Timestamp("2024-11-16"),
        "worst_week_requests": 4030,
        "worst_week_failed_not_counted": 2592,
        "avg_weighted_blocking": 0.0,
        "coverage_ratio": 0.5,
        "latest_protocol": "tls",
        "latest_intelligence_state": "NO_ACTIVE_ESCALATION",
        "latest_confidence_level": "LOW",
        "reporting_version": "asn_behavior_profile_mart_v10",
        "intelligence_version": "protocol_relationships_v3",
        "snapshot_at": SNAPSHOT,
    }
    row.update(values)
    return row


NO_WEEK = {
    "worst_week_app": None,
    "worst_week_start_date": None,
    "worst_week_requests": None,
    "worst_week_failed_not_counted": None,
}


def _frame():
    """One row per band, covering the figure cases.

    Not in ASN order, as from the service, and each network has its own
    figures, so a figure shown for the wrong network fails a test.
    """
    return pd.DataFrame([
        _row(
            "64503", score_band="LOW", app_requests=9727,
            app_requests_failed_not_counted=0, app_requests_failed_share=0.0,
            worst_week_start_date=pd.Timestamp("2025-05-24"),
            worst_week_requests=585, worst_week_failed_not_counted=0,
        ),
        _row("64500", score_band="HIGH"),
        # The worst week also had 69 failures counted as blocking signals
        # (2,426 failed in all); the mart leaves them out of the 2,357.
        _row(
            "64504", score_band="INSUFFICIENT_EVIDENCE", app_requests=313907,
            app_requests_failed_not_counted=8740,
            app_requests_failed_share=8740 / 313907,
            worst_week_requests=3633, worst_week_failed_not_counted=2357,
        ),
        _row(
            "64502", score_band="MODERATE", app_requests=1651,
            app_requests_failed_not_counted=3,
            app_requests_failed_share=3 / 1651, **NO_WEEK,
        ),
        _row(
            "64501", score_band="ELEVATED", app_requests=0,
            app_requests_failed_not_counted=0, app_requests_failed_share=None,
            **NO_WEEK,
        ),
    ])


def _call_service(frame):
    services.marts.get_asn_behavior.clear()
    with patch.object(services.marts, "run_query", return_value=frame) as query:
        try:
            return services.marts.get_asn_behavior(), query
        finally:
            services.marts.get_asn_behavior.clear()


def test_service_selects_and_accepts_the_new_columns():
    out, query = _call_service(_frame())
    assert len(out) == 5
    sql = query.call_args.args[0]
    for column in NEW_COLUMNS:
        assert re.search(rf"\b{column},", sql), column


@pytest.mark.parametrize("column", NEW_COLUMNS)
def test_service_requires_each_new_column(column):
    with pytest.raises(DataUnavailable):
        _call_service(_frame().drop(columns=column))


@pytest.mark.parametrize("column", [
    "app_requests",
    "app_requests_failed_not_counted",
    "country_app_requests_failed_share",
    # Required before TD-190 too.
    "display_asn",
    "score_band",
    "kenya_blocking_signal_rate_per_1000",
])
def test_service_rejects_null_in_non_nullable_column(column):
    frame = _frame()
    frame[column] = frame[column].astype("object")
    frame.loc[0, column] = None
    with pytest.raises(DataUnavailable):
        _call_service(frame)


def _run_page():
    """Run the page on the stub frame; also capture the frame sent to CSV."""
    csv_frames = []
    with patch.object(
        services.marts, "get_asn_behavior", return_value=_frame()
    ), patch.object(
        components.trust,
        "csv_download_button",
        side_effect=lambda df, **kwargs: csv_frames.append(df.copy()),
    ):
        at = st_testing.AppTest.from_file(
            str(ASN_PAGE), default_timeout=30
        ).run()
    assert not at.exception
    return at, csv_frames


def _figures(asn):
    """The two new figures as shown for one network."""
    with patch.object(services.marts, "get_asn_behavior", return_value=_frame()):
        at = st_testing.AppTest.from_file(
            str(ASN_PAGE), default_timeout=30
        ).run()
        at.selectbox[0].set_value(asn).run()
    assert not at.exception
    shown = {}
    for element in at.markdown:
        label, separator, value = element.value.partition("  \n")
        if separator:
            shown[label.strip("*")] = value
    return (
        shown["Failed requests not counted as blocking"],
        shown["Worst week for one app"],
    )


def test_figures_with_ordinary_values():
    assert _figures("AS64500") == (
        "6,858 of 227,628 (3.0%); all of Kenya: 2.2%",
        "Telegram, week of 16 November 2024: 2,592 of 4,030 requests failed "
        "and weren't counted (64%)",
    )


def test_worst_week_with_counted_and_uncounted_failures():
    # 2,426 requests failed that week and 69 of them were counted: the text
    # gives the uncounted ones and says so.
    assert _figures("AS64504")[1] == (
        "Telegram, week of 16 November 2024: 2,357 of 3,633 requests failed "
        "and weren't counted (65%)"
    )


def test_figures_with_no_app_requests():
    assert _figures("AS64501") == (
        "No app tests on this network",
        "No week had enough tests of one app",
    )


def test_figures_with_no_qualifying_week():
    assert _figures("AS64502") == (
        "3 of 1,651 (0.2%); all of Kenya: 2.2%",
        "No week had enough tests of one app",
    )


def test_figures_with_worst_week_of_zero():
    assert _figures("AS64503") == (
        "0 of 9,727 (0.0%); all of Kenya: 2.2%",
        "No uncounted failures in any week with enough tests",
    )


def test_app_names_and_percentages_through_the_real_service():
    """Page and service together, on column types like BigQuery's."""
    def week(asn, app, failed, requests):
        return _row(
            asn, worst_week_app=app, worst_week_requests=requests,
            worst_week_failed_not_counted=failed,
            worst_week_start_date=date(2024, 6, 22),
        )

    frame = pd.DataFrame([
        week("64510", "whatsapp", 2, 40),
        week("64511", "signal", 498, 5000),  # 9.96% is shown as 10%
        week("64512", "telegram", 106, 1000),
        _row("64513", **NO_WEEK),
    ]).astype({
        "app_requests": "Int64",
        "worst_week_requests": "Int64",
        "worst_week_failed_not_counted": "Int64",
    })
    services.marts.get_asn_behavior.clear()
    try:
        with patch.object(services.marts, "run_query", return_value=frame):
            at = st_testing.AppTest.from_file(
                str(ASN_PAGE), default_timeout=30
            ).run()
    finally:
        services.marts.get_asn_behavior.clear()
    assert not at.exception
    assert list(at.dataframe[0].value["worst_week_for_one_app"]) == [
        "WhatsApp, week of 22 June 2024: 2 of 40 requests failed and weren't "
        "counted (5.0%)",
        "Signal, week of 22 June 2024: 498 of 5,000 requests failed and "
        "weren't counted (10%)",
        "Telegram, week of 22 June 2024: 106 of 1,000 requests failed and "
        "weren't counted (11%)",
        "No week had enough tests of one app",
    ]


def test_all_five_labels_and_table_columns():
    at, csv_frames = _run_page()
    table = at.dataframe[0].value
    assert list(table["score_band"]) == [
        "5× the Kenya rate or more",
        "2–5× the Kenya rate",
        "1–2× the Kenya rate",
        "Below the Kenya rate",
        "Not enough tests to say",
    ]
    columns = list(table.columns)
    after_band = columns.index("score_band") + 1
    assert columns[after_band:after_band + 2] == [
        "failed_requests_not_counted",
        "worst_week_for_one_app",
    ]
    assert list(table["failed_requests_not_counted"]) == [
        "6,858 of 227,628 (3.0%)",
        "No app tests on this network",
        "3 of 1,651 (0.2%)",
        "0 of 9,727 (0.0%)",
        "8,740 of 313,907 (2.8%)",
    ]
    assert list(table["worst_week_for_one_app"]) == [
        "Telegram, week of 16 November 2024: 2,592 of 4,030 requests failed "
        "and weren't counted (64%)",
        "No week had enough tests of one app",
        "No week had enough tests of one app",
        "No uncounted failures in any week with enough tests",
        "Telegram, week of 16 November 2024: 2,357 of 3,633 requests failed "
        "and weren't counted (65%)",
    ]
    # The CSV download is the table, without the padding that the table needs
    # for sorting, plus what each rate rests on (TD-192).
    extra = [
        "observations_non_tcp", "blocking_signals_non_tcp",
        "observed_days_non_tcp",
    ]
    unpadded = table.copy()
    for column in ("blocking_signal_rate_per_1000", "rate_vs_kenya"):
        unpadded[column] = unpadded[column].str.strip()
    pd.testing.assert_frame_equal(
        csv_frames[0].drop(columns=extra), unpadded, check_dtype=False
    )
    assert list(csv_frames[0]["observations_non_tcp"]) == [5000] * 5
    source = ASN_PAGE.read_text()
    assert '"failed_requests_not_counted": "Failed requests not counted"' in source
    # Wide enough for the longest text; "large" cut off "weren't counted".
    assert '"Worst week for one app", width=640' in source
    assert '"score_band": "Blocking-signal rate against Kenya"' in source


def test_box_follows_the_warning_and_caption_is_present():
    at, _ = _run_page()
    warnings = [w.value for w in at.warning]
    assert warnings[0].startswith("Figures on this page describe OONI measurements")
    assert warnings[1] == BOX_TEXT
    captions = [c.value for c in at.caption]
    assert CAPTION_TEXT in captions
    bullets = re.findall(r"^- (.*)$", "\n".join(captions), flags=re.M)
    assert bullets[0].startswith("blocking signals per 1,000 observations")
    assert bullets[1] == (
        "how many requests failed without being counted as blocking signals, "
        "and the worst week for one app"
    )


def test_figures_sit_between_the_band_and_the_protocol():
    source = ASN_PAGE.read_text()
    band = source.index('"Blocking-signal rate against Kenya (experimental)"')
    figures = source.index('"**Failed requests not counted as blocking**')
    protocol = source.index('c5.metric(\n    "Protocol with highest mean signal rate"')
    assert band < figures < protocol


def test_no_old_word_is_used_as_a_label():
    at, _ = _run_page()
    old = re.compile(r"\b(High|Above average|Moderate|Low)\b")
    shown = [m.label for m in at.metric] + [m.value for m in at.metric]
    shown += list(at.dataframe[0].value["score_band"])
    assert not [text for text in shown if old.search(text)]
    source = ASN_PAGE.read_text()
    assert not re.search(r"\"(High|Above average|Moderate|Low)\b[ (\"]", source)
    assert "Rate band" not in source


def test_methodology_text():
    text = METHODOLOGY.read_text()
    assert (
        "The page compares it with the same rate for all of Kenya and shows "
        "the ratio as a range: 5 times or more, 2 to 5 times, 1 to 2 times, or "
        "below it. A network with fewer than 30 observed days or 1,000 "
        'observations is labelled "Not enough tests to say". The ranges were '
        "fixed before the rates were computed."
    ) in text
    assert (
        "Failed requests that aren't counted as blocking signals add nothing to "
        "the rate. They are shown beside it, with the worst week for a single "
        "app, because a network can have few blocking signals and still have "
        "had weeks in which most requests to one app failed."
    ) in text
    entry = (
        "- **2026-12-24 — Failed requests shown on the network page (TD-190).** "
        "The page now shows failed requests that aren't counted as blocking "
        "signals. The labels High, Above average, Moderate and Low were "
        "replaced by the ratio itself. The rates have not changed."
    )
    assert entry in text
    assert text.index(entry) < text.index("**2026-12-20 — Network figure replaced")
    assert "- the network blocking-signal rates and their ranges;" in text
    assert "and their bands" not in text
    assert (
        "Line numbers refer to commit 6c0bb3f of the public repository; the "
        "SQL files they cite are unchanged at e368436, except "
        "asn_behavior_profile_mart.sql, whose line numbers refer to its "
        "version 9 at commit 1070b11."
    ) in text


def test_methodology_line_citations_point_at_the_mart():
    # The page cites version 9 at commit 1070b11, not the file as it is now.
    text = METHODOLOGY.read_text()
    cited = text[text.index("**Network blocking-signal rate and ranges**"):]
    cited = cited[:cited.index("**Onsets early in the data.**")]
    ranges = [
        (int(a), int(b)) for a, b in re.findall(r":(\d+)-(\d+)`", cited)
    ]
    assert ranges == [(281, 301), (341, 354), (686, 690), (703, 738)]

    cited_file = subprocess.run(
        ["git", "show", f"1070b11:{ASN_MART_SQL.relative_to(REPO_ROOT)}"],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )
    if cited_file.returncode != 0:
        pytest.skip("commit 1070b11 is not in this clone (shallow, as in CI)")
    lines = cited_file.stdout.split("\n")

    def block(first, last):
        return "\n".join(lines[first - 1:last])

    constants, country, network, band = (block(*r) for r in ranges)
    assert constants.startswith("WITH rate_band_thresholds AS (")
    assert "1000 AS min_observations_non_tcp" in constants
    assert "country_rate AS (" in country and country.endswith("),")
    assert "AS blocking_signal_rate_per_1000" in network
    assert band.startswith("banded AS (") and band.endswith("END AS score_band,")
