"""TD-188 (2026-12-17): guards on the OONI protocol regime chain.

Static checks of the SQL text (no BigQuery), plus a unit test of the
features validator's failure path with a stub BigQuery client:

- intelligence.protocol_signal_regimes (v5 since TD-189): TCP is labelled first;
  sparse and low-sample come before onset/isolated; ONSET precedes
  ZERO_VARIANCE; ELEVATED/SEVERE need min_blocking_signals_for_elevation (3)
  blocking-signal observations; confidence is keyed on the final state.
- features.protocol_daily_signals (v4): zero_variance_flag needs 2+ prior
  days and uses the equality tolerance; high_unknown_flag reads
  unknown_rate_for_flags.
- features.validate_protocol_daily_signals: hard failures raise.
- reporting.mart_protocol_interference_trends (v8 since TD-189): NO_BLOCKING_STATE_MEASURABLE
  maps to trend_state NOT_MEASURABLE.
- intelligence.protocol_relationships (v2): TCP maps to NOT_MEASURABLE and the
  insufficient list uses the state names regimes actually emits.
"""
import importlib.util
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
ASSETS = REPO_ROOT / "Bruin" / "assets"
FEATURES_SQL = ASSETS / "features" / "protocol_daily_signals.sql"
VALIDATOR_PY = ASSETS / "features" / "validate_protocol_daily_signals.py"
REGIMES_SQL = ASSETS / "intelligence" / "protocol_signal_regimes.sql"
RELATIONSHIPS_SQL = ASSETS / "intelligence" / "protocol_relationships.sql"
TRENDS_SQL = ASSETS / "reporting" / "protocol_interference_trends_mart.sql"


def _body(path):
    """SQL after the @bruin header, with comments removed and whitespace collapsed."""
    text = path.read_text().split("@bruin */", 1)[1]
    text = re.sub(r"--[^\n]*", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _case_ending(sql, alias):
    """The WHEN branches of the CASE ... END AS <alias> expression."""
    m = re.search(r"CASE ((?:(?!CASE ).)*?) END AS " + re.escape(alias) + r"\b", sql)
    assert m, f"no CASE ... END AS {alias}"
    return [w.strip() for w in m.group(1).split("WHEN ")[1:]]


def _index_of(branches, needle):
    for i, branch in enumerate(branches):
        if needle in branch:
            return i
    raise AssertionError(f"no branch containing {needle!r}")


# --------------------------------------------------------------------------
# intelligence.protocol_signal_regimes
# --------------------------------------------------------------------------

def test_regimes_tcp_branch_is_first_protocol_state_branch():
    branches = _case_ending(_body(REGIMES_SQL), "protocol_state")
    assert branches[0] == "protocol = 'tcp' THEN 'NO_BLOCKING_STATE_MEASURABLE'"


def test_regimes_min_blocking_signals_is_three_and_gates_elevation():
    sql = _body(REGIMES_SQL)
    assert "3 AS min_blocking_signals_for_elevation" in sql
    branches = _case_ending(sql, "protocol_state")
    isolated_z = _index_of(
        branches,
        "signal_zscore_30d >= elevated_zscore_threshold AND blocking_signal_events "
        "< min_blocking_signals_for_elevation THEN 'ISOLATED_SIGNAL'",
    )
    assert isolated_z < _index_of(branches, "THEN 'SEVERE_ELEVATION'")
    assert isolated_z < _index_of(branches, "THEN 'ELEVATED'")
    onset = _index_of(branches, "THEN 'ONSET_FROM_FLAT_BASELINE'")
    assert "blocking_signal_events >= min_blocking_signals_for_elevation" in branches[onset]


def test_regimes_onset_precedes_zero_variance_and_follows_sample_guards():
    branches = _case_ending(_body(REGIMES_SQL), "protocol_state")
    onset = _index_of(branches, "THEN 'ONSET_FROM_FLAT_BASELINE'")
    assert onset < _index_of(branches, "THEN 'ZERO_VARIANCE'")
    # A sparse or low-sample row can never be an onset.
    assert _index_of(branches, "THEN 'INSUFFICIENT_BASELINE'") < onset
    assert _index_of(branches, "THEN 'LOW_SAMPLE'") < onset


def test_regimes_confidence_keyed_on_final_state():
    sql = _body(REGIMES_SQL)
    branches = _case_ending(sql, "confidence_level")
    assert branches[:3] == [
        "protocol_state = 'NO_BLOCKING_STATE_MEASURABLE' THEN 'NOT_APPLICABLE'",
        "protocol_state = 'ONSET_FROM_FLAT_BASELINE' THEN 'MEDIUM'",
        "protocol_state = 'ISOLATED_SIGNAL' THEN 'LOW'",
    ]
    assert "min_blocking_signals_for_elevation" in sql.split("AS intelligence_guardrail_config_json")[0]
    assert "'|protocol_signal_regimes_v5'" in sql
    assert "'protocol_signal_regimes_v5' AS intelligence_version" in sql


def test_regimes_tcp_is_never_statistically_valid():
    branches = _case_ending(_body(REGIMES_SQL), "statistically_valid")
    assert branches[0] == "protocol = 'tcp' THEN FALSE"


# --------------------------------------------------------------------------
# features.protocol_daily_signals
# --------------------------------------------------------------------------

def test_features_zero_variance_needs_two_days_and_tolerance():
    sql = _body(FEATURES_SQL)
    m = re.search(r"\( (COALESCE\(b\.baseline_days_30d.*?) \) AS zero_variance_flag", sql)
    assert m, "zero_variance_flag expression not found"
    expr = m.group(1)
    assert "COALESCE(b.baseline_days_30d, 0) >= 2" in expr
    assert "COALESCE(b.baseline_signal_stddev_30d, 0) <= t.rate_equality_tolerance" in expr
    assert "COALESCE(b.baseline_signal_stddev_90d, 0) <= t.rate_equality_tolerance" in expr
    assert "NULLIF(b.baseline_signal_stddev_30d, 0)" not in sql


def test_features_high_unknown_flag_reads_unknown_rate_for_flags():
    sql = _body(FEATURES_SQL)
    assert "COALESCE(unknown_rate_for_flags, 0.0) >= 0.50 AS high_unknown_flag" in sql
    assert "(1.0 - COALESCE(unknown_rate_for_flags, 0.0))" in sql
    assert "'protocol_daily_signals_v4' AS feature_version" in sql


def test_features_onset_flag_requires_zero_variance_and_upward_move():
    sql = _body(FEATURES_SQL)
    assert (
        "( zero_variance_flag AND signal_rate > baseline_signal_rate_30d "
        "+ rate_equality_tolerance ) AS onset_from_flat_flag"
    ) in sql


# --------------------------------------------------------------------------
# features.validate_protocol_daily_signals
# --------------------------------------------------------------------------

def _load_validator():
    pytest.importorskip("google.cloud.bigquery")
    pytest.importorskip("pandas")
    spec = importlib.util.spec_from_file_location("validate_pds", VALIDATOR_PY)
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
    def __init__(self, columns, metrics):
        self._columns = columns
        self._metrics = metrics

    def get_table(self, _table_id):
        return type("T", (), {"schema": [_Field(c) for c in self._columns]})()

    def query(self, _sql):
        rows = [_Row(self._metrics)]
        return type("J", (), {"result": lambda _self: rows})()


def _clean_metrics(module):
    metrics = {name: 0 for name in module._ZERO_COUNT_FAILURES}
    metrics.update(
        row_count=10,
        distinct_feature_ids=10,
        low_sample_rows=0,
        sparse_window_rows=0,
        zero_variance_rows=0,
        null_zscore_rows=0,
        null_anomaly_rows=0,
    )
    return metrics


def test_validator_raises_on_hard_failure(monkeypatch):
    module = _load_validator()
    metrics = _clean_metrics(module)
    metrics["tcp_blocking_signal_rows"] = 2
    stub = _StubClient(module.REQUIRED_COLUMNS, metrics)
    monkeypatch.setattr(module.bigquery, "Client", lambda project=None: stub)
    with pytest.raises(RuntimeError, match="NO_BLOCKING_STATE_MEASURABLE"):
        module.materialize()


def test_validator_raises_on_missing_columns(monkeypatch):
    module = _load_validator()
    stub = _StubClient(module.REQUIRED_COLUMNS - {"onset_from_flat_flag"}, _clean_metrics(module))
    monkeypatch.setattr(module.bigquery, "Client", lambda project=None: stub)
    with pytest.raises(RuntimeError, match="missing_columns=onset_from_flat_flag"):
        module.materialize()


def test_validator_passes_clean_table(monkeypatch):
    module = _load_validator()
    stub = _StubClient(module.REQUIRED_COLUMNS, _clean_metrics(module))
    monkeypatch.setattr(module.bigquery, "Client", lambda project=None: stub)
    frame = module.materialize()
    assert list(frame["status"]) == ["passed"]


def test_validator_checks_v4_contract():
    text = VALIDATOR_PY.read_text()
    for column in ("blocking_signal_events", "unknown_rate_for_flags", "onset_from_flat_flag",
                   "high_unknown_flag", "coverage_score"):
        assert f'"{column}"' in text
    assert 'EXPECTED_FEATURE_VERSION = "protocol_daily_signals_v4"' in text
    assert "onset_from_flat_flag AND NOT zero_variance_flag" in text


def test_consumers_depend_on_validator():
    for path in (
        REGIMES_SQL,
        TRENDS_SQL,
        ASSETS / "intelligence" / "protocol_lag_relationships.sql",
        ASSETS / "reporting" / "asn_behavior_profile_mart.sql",
    ):
        header = path.read_text().split("@bruin */", 1)[0]
        assert "  - features.validate_protocol_daily_signals" in header, path.name


# --------------------------------------------------------------------------
# reporting.mart_protocol_interference_trends
# --------------------------------------------------------------------------

def test_trends_mart_maps_not_measurable():
    sql = _body(TRENDS_SQL)
    branches = _case_ending(sql, "trend_state")
    assert branches[0] == "r.protocol_state = 'NO_BLOCKING_STATE_MEASURABLE' THEN 'NOT_MEASURABLE'"
    # TD-189 (v8): the share-based state is share_state; protocol_state
    # then splits escalated days by network count.
    state = _case_ending(sql, "share_state")
    assert state[0] == "a.not_measurable_share_min >= 1.0 THEN 'NO_BLOCKING_STATE_MEASURABLE'"
    # TD-189 (v8): onsets count as escalated (and so as elevated).
    assert (
        "protocol_state IN ( 'SEVERE_ELEVATION', 'ELEVATED', 'ONSET_FROM_FLAT_BASELINE' ) "
        "AS is_escalated"
    ) in sql
    assert "SUM(IF(is_escalated, observation_count, 0)) AS obs_elevated" in sql
    assert "'protocol_interference_trends_mart_v8' AS reporting_version" in sql


# --------------------------------------------------------------------------
# intelligence.protocol_relationships
# --------------------------------------------------------------------------

def test_relationships_state_mapping():
    sql = _body(RELATIONSHIPS_SQL)
    branches = _case_ending(sql, "intelligence_state")
    assert branches[0] == "r.protocol_state = 'NO_BLOCKING_STATE_MEASURABLE' THEN 'NOT_MEASURABLE'"
    assert branches[1] == (
        "r.protocol_state IN ('LOW_SAMPLE', 'INSUFFICIENT_BASELINE', 'ZERO_VARIANCE', "
        "'INVALID_STATISTICS') THEN 'INSUFFICIENT_DATA'"
    )
    assert "SPARSE_WINDOW" not in sql and "ZERO_VARIANCE_BASELINE" not in sql
    assert "'ONSET_FROM_FLAT_BASELINE'" in branches[2] and "'ONSET_FROM_FLAT_BASELINE'" in branches[3]
    assert "ISOLATED_SIGNAL" not in sql
    confidence = _case_ending(sql, "final_confidence_level")
    assert confidence[0] == "r.confidence_level = 'NOT_APPLICABLE' THEN 'NOT_APPLICABLE'"
