"""The table checks of TD-194, run on made-up tables (tests/bigquery_on_duckdb.py).

Each check's own query, taken from the asset's header, has to give 0 on correct
tables and more than 0 on each break it is meant to see. The breaks it can't see
are listed too, so that its limits are written down and tested.

This tests the checks, not the tables. Tables are named as DuckDB sees them
(with an underscore for the dot), so the check-coverage page, which looks for a
table's name in a test, doesn't count this file as a test of the table.
"""

import re

import pytest

from bigquery_on_duckdb import ASSETS, connect, header, need_duckdb_and_sqlglot, to_duckdb

need_duckdb_and_sqlglot()


def checks_of_td_194():
    found = {}
    for path in sorted(ASSETS.rglob("*.sql")):
        asset = header(path.relative_to(ASSETS))
        for check in asset.get("custom_checks") or []:
            if "TD-194" in check.get("description", ""):
                assert check["value"] == 0
                found[asset["name"].replace(".", "_"), check["name"]] = check["query"]
    return found


CHECKS = checks_of_td_194()

OBSERVED = ("dns", "tcp", "tls", "http")

# Three months, six tests, three networks. One network has no number.
CORRECT_TABLES = [
    """
    CREATE TABLE stg_ooni_measurements AS
    SELECT concat_ws('-', test_name, probe_asn, d) AS measurement_id, test_name, probe_asn,
           'XX' AS country, CAST(d AS DATE) AS measurement_date
    FROM unnest(['dnscheck', 'psiphon', 'signal', 'telegram', 'tor', 'whatsapp']) AS a(test_name)
    CROSS JOIN unnest([64496, 64497, NULL]) AS b(probe_asn)
    CROSS JOIN unnest(['2024-01-10', '2024-01-11', '2024-02-10', '2024-03-31']) AS c(d)
    """,
    "CREATE TABLE stg_ooni_measurement_summary AS FROM stg_ooni_measurements",
    "CREATE TABLE int_ooni_measurement_verdicts_candidate AS FROM stg_ooni_measurement_summary",
    "CREATE TABLE int_ooni_measurement_verdicts AS FROM int_ooni_measurement_verdicts_candidate",
    # tor has no observations.
    *[
        f"CREATE TABLE stg_ooni_{p}_observations AS FROM stg_ooni_measurements WHERE test_name != 'tor'"
        for p in OBSERVED
    ],
    "CREATE TABLE int_ooni_experiment_results AS SELECT *, "
    "CASE WHEN test_name = 'signal' AND measurement_date = '2024-01-10' THEN 'SIG-B3' END AS ooni_zero_accuracy_rule_id "
    "FROM ("
    + " UNION ALL ".join(f"SELECT '{p}' AS protocol, * FROM stg_ooni_{p}_observations" for p in OBSERVED)
    + ")",
    "CREATE TABLE marts_fact_ooni_censorship_signals AS "
    "FROM int_ooni_experiment_results WHERE ooni_zero_accuracy_rule_id IS NULL",
    """
    CREATE TABLE marts_fact_protocol_blocking_summary AS
    SELECT CAST(date_trunc('month', measurement_date) AS DATE) AS month_date, country, test_name, protocol,
           count(*) AS total_experiment_results
    FROM marts_fact_ooni_censorship_signals GROUP BY ALL
    """,
    """
    CREATE TABLE features_protocol_daily_signals AS
    SELECT measurement_date, country, protocol, test_name AS test_family,
           coalesce(CAST(probe_asn AS VARCHAR), 'unknown') AS asn,
           count(DISTINCT measurement_id) AS measurement_count, count(*) AS observation_count
    FROM marts_fact_ooni_censorship_signals GROUP BY ALL
    """,
    """
    CREATE TABLE features_ooni_weekly_signals AS
    SELECT DISTINCT CAST(date_trunc('week', measurement_date) AS DATE) AS week_start_date, country, test_name
    FROM int_ooni_measurement_verdicts
    """,
    """
    CREATE TABLE reporting_mart_protocol_interference_trends AS
    SELECT measurement_date AS date_key, protocol, sum(measurement_count) AS measurement_volume,
           sum(observation_count) AS observation_volume,
           CASE protocol WHEN 'dns' THEN 'SEVERE_ELEVATION' WHEN 'tls' THEN 'ELEVATED'
                         WHEN 'http' THEN 'SINGLE_NETWORK_ANOMALY' ELSE 'NORMAL_RANGE' END AS protocol_state,
           CASE protocol WHEN 'dns' THEN 'SEVERE' WHEN 'tls' THEN 'ELEVATED'
                         WHEN 'http' THEN 'ELEVATED' END AS escalation_level,
           CASE protocol WHEN 'dns' THEN 2 WHEN 'tls' THEN 3 WHEN 'http' THEN 1 ELSE 0 END AS escalated_networks
    FROM features_protocol_daily_signals GROUP BY ALL
    """,
    """
    CREATE TABLE reporting_asn_behavior_profile_mart AS
    SELECT asn, sum(observation_count) AS observation_count FROM features_protocol_daily_signals GROUP BY asn
    """,
]

DATE_COLUMN = {
    "marts_fact_protocol_blocking_summary": "month_date",
    "features_ooni_weekly_signals": "week_start_date",
    "reporting_mart_protocol_interference_trends": "date_key",
}
ASN_TABLES = ("features_protocol_daily_signals", "reporting_asn_behavior_profile_mart")


def break_sql(table, kind):
    date = DATE_COLUMN.get(table, "measurement_date")
    network = "asn = '64496'" if table in ASN_TABLES else "probe_asn = 64496"
    no_number = "asn = 'unknown'" if table in ASN_TABLES else "probe_asn IS NULL"
    return {
        "empty": f"DELETE FROM {table}",
        "one network lost": f"DELETE FROM {table} WHERE {network}",
        "the network without a number lost": f"DELETE FROM {table} WHERE {no_number}",
        "one month lost": f"DELETE FROM {table} WHERE month({date}) = 2",
        "one test lost": f"DELETE FROM {table} WHERE test_name = 'telegram'",
        "one protocol lost": f"DELETE FROM {table} WHERE protocol = 'tcp'",
        "every row twice": f"INSERT INTO {table} FROM {table}",
        "a row of another country": f"INSERT INTO {table} SELECT * REPLACE ('YY' AS country) FROM {table} LIMIT 1",
        "a row without a country": f"INSERT INTO {table} SELECT * REPLACE (NULL AS country) FROM {table} LIMIT 1",
        "observations too low": f"UPDATE {table} SET observation_count = observation_count - 1 WHERE {network}",
        "measurement volume wrong": f"UPDATE {table} SET measurement_volume = measurement_volume + 1",
        "observation volume wrong": f"UPDATE {table} SET observation_volume = observation_volume + 1",
        # The trends table's states.
        "no state": f"UPDATE {table} SET protocol_state = NULL WHERE protocol = 'tcp'",
        "severe day without its level": f"UPDATE {table} SET escalation_level = NULL WHERE protocol = 'dns'",
        "elevated day without its level": f"UPDATE {table} SET escalation_level = NULL WHERE protocol = 'tls'",
        "single-network day without its level": f"UPDATE {table} SET escalation_level = NULL WHERE protocol = 'http'",
        "quiet day with a level": f"UPDATE {table} SET escalation_level = 'ELEVATED', escalated_networks = 2 "
        "WHERE protocol = 'tcp'",
        "severe day with one network": f"UPDATE {table} SET escalated_networks = 1 WHERE protocol = 'dns'",
    }[kind]


NETWORKS = ["one network lost", "the network without a number lost"]
COUNTRIES = ["a row of another country", "a row without a country"]
ROWS = ["empty", "one month lost", "every row twice"]
STATES = [
    "no state",
    "severe day without its level",
    "elevated day without its level",
    "single-network day without its level",
    "quiet day with a level",
    "severe day with one network",
]

BY_TEST_AND_MONTH = (ROWS + NETWORKS + ["one test lost"] + COUNTRIES, [])
COUNTRY = (["empty"] + COUNTRIES, ["one month lost", "one test lost", "every row twice"])

# (table, check): (breaks it must see, breaks it can't see)
EXPECTED = {
    ("stg_ooni_measurements", "every_test_has_rows_in_every_month"): (
        ["empty", "one month lost", "one test lost"],
        NETWORKS + ["every row twice"] + COUNTRIES,
    ),
    ("stg_ooni_measurement_summary", "rows_match_source_by_test_and_month"): BY_TEST_AND_MONTH,
    ("int_ooni_measurement_verdicts_candidate", "rows_match_source_by_test_and_month"): BY_TEST_AND_MONTH,
    ("int_ooni_measurement_verdicts", "rows_match_source_by_test_and_month"): BY_TEST_AND_MONTH,
    ("int_ooni_experiment_results", "rows_match_observations_by_protocol_and_month"): (
        BY_TEST_AND_MONTH[0] + ["one protocol lost"],
        [],
    ),
    ("marts_fact_ooni_censorship_signals", "rows_match_scored_results_by_test_and_month"): (
        BY_TEST_AND_MONTH[0] + ["one protocol lost"],
        [],
    ),
    ("marts_fact_protocol_blocking_summary", "totals_match_fact_by_month_test_and_protocol"): (
        ROWS + ["one test lost", "one protocol lost"] + COUNTRIES,
        [],
    ),
    ("features_protocol_daily_signals", "observations_match_fact_by_network_protocol_and_month"): (
        ROWS + NETWORKS + ["one protocol lost"] + COUNTRIES,
        [],
    ),
    ("reporting_mart_protocol_interference_trends", "volumes_match_daily_signals_by_protocol_and_month"): (
        ROWS + ["one protocol lost", "measurement volume wrong", "observation volume wrong"],
        STATES,
    ),
    ("reporting_asn_behavior_profile_mart", "observations_match_daily_signals_by_network"): (
        ["empty", "every row twice", "observations too low"] + NETWORKS,
        [],
    ),
    ("features_ooni_weekly_signals", "one_row_per_week_and_test"): (
        ["empty", "every row twice"],
        ["one month lost", "one test lost"],  # weekly_counts_match_independent_recount sees these
    ),
    ("reporting_mart_protocol_interference_trends", "escalated_days_have_an_escalated_network"): (
        STATES,
        ["empty", "one month lost", "every row twice"],  # the volumes check sees these
    ),
    **{
        (table, "only_the_configured_country"): COUNTRY
        for table in (
            "stg_ooni_measurements",
            "stg_ooni_measurement_summary",
            "int_ooni_measurement_verdicts_candidate",
            "int_ooni_measurement_verdicts",
            "int_ooni_experiment_results",
            "marts_fact_ooni_censorship_signals",
            "marts_fact_protocol_blocking_summary",
            "features_ooni_weekly_signals",
        )
    },
    ("features_protocol_daily_signals", "only_the_configured_country"): (
        ["empty"] + COUNTRIES,
        ["one month lost", "every row twice"],
    ),
}

# The table or tables a check compares with.
SOURCES = {
    ("stg_ooni_measurement_summary", "rows_match_source_by_test_and_month"): ["stg_ooni_measurements"],
    ("int_ooni_measurement_verdicts_candidate", "rows_match_source_by_test_and_month"): ["stg_ooni_measurement_summary"],
    ("int_ooni_measurement_verdicts", "rows_match_source_by_test_and_month"): ["int_ooni_measurement_verdicts_candidate"],
    ("int_ooni_experiment_results", "rows_match_observations_by_protocol_and_month"): [
        f"stg_ooni_{p}_observations" for p in OBSERVED
    ],
    ("marts_fact_ooni_censorship_signals", "rows_match_scored_results_by_test_and_month"): ["int_ooni_experiment_results"],
    ("marts_fact_protocol_blocking_summary", "totals_match_fact_by_month_test_and_protocol"): [
        "marts_fact_ooni_censorship_signals"
    ],
    ("features_protocol_daily_signals", "observations_match_fact_by_network_protocol_and_month"): [
        "marts_fact_ooni_censorship_signals"
    ],
    ("reporting_mart_protocol_interference_trends", "volumes_match_daily_signals_by_protocol_and_month"): [
        "features_protocol_daily_signals"
    ],
    ("reporting_asn_behavior_profile_mart", "observations_match_daily_signals_by_network"): [
        "features_protocol_daily_signals"
    ],
}


@pytest.fixture(scope="module")
def tables():
    con = connect()
    for statement in CORRECT_TABLES:
        con.execute(statement)
    return con


@pytest.fixture(scope="module")
def queries():
    return {key: to_duckdb(query) for key, query in CHECKS.items()}


def after(con, query, *statements):
    """The check's answer after the statements, which are then undone."""
    con.execute("BEGIN")
    try:
        for statement in statements:
            con.execute(statement)
        return con.execute(query).fetchone()[0]
    finally:
        con.execute("ROLLBACK")


def name(value):
    return ".".join(value) if isinstance(value, tuple) else value


def test_every_check_is_listed_here():
    assert set(EXPECTED) == set(CHECKS)


@pytest.mark.parametrize("key", CHECKS, ids=name)
def test_correct_rows_give_0(tables, queries, key):
    assert after(tables, queries[key]) == 0


@pytest.mark.parametrize(
    "key, kind", [(key, kind) for key, (seen, _) in EXPECTED.items() for kind in seen], ids=name
)
def test_a_break_gives_more_than_0(tables, queries, key, kind):
    assert after(tables, queries[key], break_sql(key[0], kind)) > 0


@pytest.mark.parametrize(
    "key, kind", [(key, kind) for key, (_, unseen) in EXPECTED.items() for kind in unseen], ids=name
)
def test_what_a_check_cannot_see(tables, queries, key, kind):
    assert after(tables, queries[key], break_sql(key[0], kind)) == 0


@pytest.mark.parametrize("key", SOURCES, ids=name)
def test_rows_that_the_source_does_not_have(tables, queries, key):
    for source in SOURCES[key]:
        assert after(tables, queries[key], break_sql(source, "one month lost")) > 0, source


@pytest.mark.parametrize("key", SOURCES, ids=name)
def test_both_sides_empty(tables, queries, key):
    statements = [break_sql(table, "empty") for table in (key[0], *SOURCES[key])]
    assert after(tables, queries[key], *statements) == 1


def test_networks_of_the_profile_mart(tables, queries):
    key = ("reporting_asn_behavior_profile_mart", "observations_match_daily_signals_by_network")
    both = (key[0], "features_protocol_daily_signals")
    only_in_the_mart = break_sql(both[1], "one network lost")
    assert after(tables, queries[key], only_in_the_mart) == 1
    no_name = [f"UPDATE {t} SET asn = NULL WHERE asn = 'unknown'" for t in both]
    assert after(tables, queries[key], *no_name) == 0  # the same row on both sides
    no_counts = [f"UPDATE {t} SET observation_count = NULL" for t in both]
    assert after(tables, queries[key], *no_counts) == 3  # empty isn't equal to empty here


def test_the_six_tests_are_the_ones_the_downloader_asks_for():
    """facebookmessenger is asked for too, but there has never been a row of it."""
    script = (ASSETS.parents[1] / "scripts" / "download_ooni.ps1").read_text(encoding="utf-8")
    asked_for = set(re.findall(r'"(\w+)"', re.search(r"^\$Tests = @\((.*?)\)", script, re.M).group(1)))
    query = CHECKS["stg_ooni_measurements", "every_test_has_rows_in_every_month"]
    checked = set(re.findall(r"'(\w+)'", re.search(r"UNNEST\(\[(.*?)\]\)", query).group(1)))
    assert asked_for - checked == {"facebookmessenger"}
    assert checked <= asked_for
