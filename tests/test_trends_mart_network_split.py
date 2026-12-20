"""TD-189 (2026-12-19): audit Phase 1c, part A.

Static checks of the SQL text and asset headers (no BigQuery), plus unit
tests of the intelligence validator's failure path with a stub BigQuery
client:

- intelligence.protocol_signal_regimes (v5): stress counts rises only;
  ONSET and ISOLATED_SIGNAL carry fixed values.
- reporting.mart_protocol_interference_trends (v8): an escalated day with
  one escalated network is SINGLE_NETWORK_ANOMALY; the elevated share
  includes SEVERE rows; INSUFFICIENT_DATA confidence is LOW; stress and
  confidence on escalated days come from the escalated cells.
- intelligence.validate_ooni_intelligence_contracts: raises on any hard
  failure, runs on the BigQuery connection, and both reporting marts
  depend on it.
"""
import importlib.util
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
ASSETS = REPO_ROOT / "Bruin" / "assets"
REGIMES_SQL = ASSETS / "intelligence" / "protocol_signal_regimes.sql"
TRENDS_SQL = ASSETS / "reporting" / "protocol_interference_trends_mart.sql"
ASN_MART_SQL = ASSETS / "reporting" / "asn_behavior_profile_mart.sql"
VALIDATOR_PY = ASSETS / "intelligence" / "validate_ooni_intelligence_contracts.py"
FEATURES_VALIDATOR_PY = ASSETS / "features" / "validate_protocol_daily_signals.py"


def _body(path):
    """SQL after the @bruin header, with comments removed and whitespace collapsed."""
    text = path.read_text().split("@bruin */", 1)[1]
    text = re.sub(r"--[^\n]*", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _header(path):
    return path.read_text().split("@bruin", 2)[1]


def _case_ending(sql, alias):
    """The WHEN branches of the CASE ... END AS <alias> expression."""
    m = re.search(r"CASE ((?:(?!CASE ).)*?) END AS " + re.escape(alias) + r"\b", sql)
    assert m, f"no CASE ... END AS {alias}"
    return [w.strip() for w in m.group(1).split("WHEN ")[1:]]


# --------------------------------------------------------------------------
# intelligence.protocol_signal_regimes
# --------------------------------------------------------------------------

def test_regimes_stress_counts_rises_only():
    sql = _body(REGIMES_SQL)
    branches = _case_ending(sql, "protocol_stress_score")
    assert branches[0] == "protocol_state = 'NO_BLOCKING_STATE_MEASURABLE' THEN NULL"
    assert branches[1] == (
        "protocol_state = 'ISOLATED_SIGNAL' THEN "
        "100.0 * elevated_zscore_threshold / stress_score_cap_zscore"
    )
    assert branches[2] == "protocol_state = 'ONSET_FROM_FLAT_BASELINE' THEN 100.0"
    assert "GREATEST(signal_zscore_30d, 0)" in branches[3]
    stress = " ".join(branches)
    assert "ABS(" not in stress


# --------------------------------------------------------------------------
# reporting.mart_protocol_interference_trends
# --------------------------------------------------------------------------

def test_trends_mart_single_network_anomaly_needs_exactly_one_network():
    sql = _body(TRENDS_SQL)
    branches = _case_ending(sql, "protocol_state")
    assert branches[0] == (
        "s.share_state IN ('SEVERE_ELEVATION', 'ELEVATED') AND "
        "s.driving.escalated_networks >= t.min_escalated_networks THEN s.share_state"
    )
    assert branches[1] == (
        "s.share_state IN ('SEVERE_ELEVATION', 'ELEVATED') AND "
        "s.driving.escalated_networks = 1 THEN 'SINGLE_NETWORK_ANOMALY' ELSE s.share_state"
    )
    assert "2 AS min_escalated_networks" in sql
    trend = _case_ending(sql, "trend_state")
    assert "r.protocol_state = 'SINGLE_NETWORK_ANOMALY' THEN 'SINGLE_NETWORK_ANOMALY'" in trend
    for column in ("r.escalation_level", "r.escalated_networks", "r.measured_networks"):
        assert column in sql


def test_trends_mart_counts_networks_per_family():
    sql = _body(TRENDS_SQL)
    assert "COUNT(DISTINCT IF(is_escalated, asn, NULL)) AS escalated_networks" in sql
    assert (
        "COUNT(DISTINCT IF( protocol_state NOT IN ( 'INSUFFICIENT_BASELINE', "
        "'LOW_SAMPLE', 'NO_BLOCKING_STATE_MEASURABLE' ), asn, NULL )) AS measured_networks"
    ) in sql


def test_trends_mart_elevated_share_includes_severe_rows():
    sql = _body(TRENDS_SQL)
    assert (
        "protocol_state IN ( 'SEVERE_ELEVATION', 'ELEVATED', 'ONSET_FROM_FLAT_BASELINE' ) "
        "AS is_escalated"
    ) in sql
    assert "SUM(IF(is_escalated, observation_count, 0)) AS obs_elevated" in sql


def test_trends_mart_confidence_and_stress_from_escalated_cells():
    sql = _body(TRENDS_SQL)
    confidence = _case_ending(sql, "confidence_level")
    # The first CASE ending AS confidence_level is regime_daily's.
    assert confidence == [
        "s.share_state = 'NO_BLOCKING_STATE_MEASURABLE' THEN 'NOT_APPLICABLE'",
        "s.share_state IN ('SEVERE_ELEVATION', 'ELEVATED') THEN s.driving.escalated_confidence_level",
        "s.share_state = 'INSUFFICIENT_DATA' THEN 'LOW' ELSE s.driving.family_confidence_level",
    ]
    # v9: a non-escalated day's stress also leaves out escalated cells.
    assert (
        "WHEN s.share_state IN ('SEVERE_ELEVATION', 'ELEVATED') THEN "
        "s.driving.escalated_stress_max ELSE s.driving.stress_max_non_escalated "
        "END AS protocol_stress_score"
    ) in sql
    assert (
        "MAX(IF( protocol_state != 'ISOLATED_SIGNAL' AND NOT is_escalated, "
        "protocol_stress_score, NULL )) AS stress_max_non_escalated"
    ) in sql


def test_trends_mart_baseline_denominators_skip_null_baselines():
    sql = _body(TRENDS_SQL)
    denominator = "NULLIF(SUM(IF(baseline_signal_rate_30d IS NOT NULL, observation_count, 0)), 0)"
    assert f"{denominator} ) AS rolling_baseline" in sql
    assert f"{denominator} ) AS anomaly_delta" in sql


def test_trends_mart_version_and_network_check():
    sql = _body(TRENDS_SQL)
    assert "'protocol_interference_trends_mart_v9' AS reporting_version" in sql
    assert "name: escalated_days_have_an_escalated_network" in TRENDS_SQL.read_text()


# --------------------------------------------------------------------------
# intelligence.validate_ooni_intelligence_contracts
# --------------------------------------------------------------------------

def _connection(path):
    m = re.search(r"^connection: (\S+)$", _header(path), re.MULTILINE)
    assert m, f"no connection in {path.name}"
    return m.group(1)


def test_validator_is_on_the_bigquery_connection():
    assert _connection(VALIDATOR_PY) == _connection(FEATURES_VALIDATOR_PY) == "bigquery-default"


def test_both_reporting_marts_depend_on_validator():
    for path in (TRENDS_SQL, ASN_MART_SQL):
        header = path.read_text().split("@bruin */", 1)[0]
        assert "  - intelligence.validate_ooni_intelligence_contracts" in header, path.name


def _load_validator():
    pytest.importorskip("google.cloud.bigquery")
    pytest.importorskip("pandas")
    spec = importlib.util.spec_from_file_location("validate_ooni_intel", VALIDATOR_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Field:
    def __init__(self, name):
        self.name = name


class _Row(dict):
    def keys(self):  # noqa: D401 - mimic bigquery.Row
        return list(super().keys())


class _StubClient:
    """Serves each table's schema and metrics; the query names its table."""

    def __init__(self, module, overrides=None, drop_columns=None):
        self._module = module
        self._overrides = overrides or {}
        self._drop = drop_columns or {}

    def get_table(self, table_id):
        columns = self._module.CONTRACTS[table_id]["required_columns"] - self._drop.get(table_id, set())
        return type("T", (), {"schema": [_Field(c) for c in columns]})()

    def query(self, sql):
        table_id = re.search(r"FROM `([^`]+)`", sql).group(1)
        contract = self._module.CONTRACTS[table_id]
        metrics = {"row_count": 10, "distinct_ids": 10, "null_ids": 0}
        metrics.update({label: 0 for label in contract["zero_counts"]})
        metrics.update(self._overrides.get(table_id, {}))
        rows = [_Row(metrics)]
        return type("J", (), {"result": lambda _self: rows})()


def test_intelligence_validator_raises_and_lists_every_failure(monkeypatch):
    module = _load_validator()
    stub = _StubClient(
        module,
        overrides={
            module.REGIMES_TABLE: {"protocol_state_outside_accepted_set": 3},
            module.RELATIONSHIPS_TABLE: {"distinct_ids": 9},
        },
        drop_columns={module.LAG_TABLE: {"relationship_state"}},
    )
    monkeypatch.setattr(module.bigquery, "Client", lambda project=None: stub)
    with pytest.raises(RuntimeError) as excinfo:
        module.materialize()
    message = str(excinfo.value)
    assert "protocol_state_outside_accepted_set (3 rows)" in message
    assert "protocol_relationship_id_not_unique" in message
    assert "missing_columns=relationship_state" in message


def test_intelligence_validator_passes_clean_tables(monkeypatch):
    module = _load_validator()
    stub = _StubClient(module)
    monkeypatch.setattr(module.bigquery, "Client", lambda project=None: stub)
    frame = module.materialize()
    assert list(frame["status"]) == ["passed"] * 3


def test_intelligence_validator_checks_consumer_columns_and_value_sets():
    module = _load_validator()
    regimes = module.CONTRACTS[module.REGIMES_TABLE]
    for column in ("test_family", "asn", "observation_count", "protocol_stress_score",
                   "regime_confidence", "blocking_signal_events"):
        assert column in regimes["required_columns"]
    relationships = module.CONTRACTS[module.RELATIONSHIPS_TABLE]
    for column in ("test_family", "asn", "signal_rate", "strongest_driver_protocol",
                   "strongest_driver_lag_days", "strongest_relationship_state"):
        assert column in relationships["required_columns"]
    assert "SINGLE_NETWORK_ANOMALY" not in module.REGIME_PROTOCOL_STATES
    assert set(module.REGIME_CONFIDENCE_LEVELS) == {"HIGH", "MEDIUM", "LOW", "NOT_APPLICABLE"}
    assert "protocol_stress_score_outside_0_100" in regimes["zero_counts"]
