"""@bruin
name: intelligence.validate_ooni_intelligence_contracts
type: python
image: python:3.12
connection: bigquery-default

tags:
  - validation
  - intelligence_bq
  - dataset_ooni

description: |
  Validates the three OONI intelligence tables in BigQuery
  (intelligence.protocol_signal_regimes, intelligence.protocol_lag_relationships,
  intelligence.protocol_relationships) and fails the run on any hard failure.

  For each table it checks: the columns the reporting marts read are
  present; the id column is unique and never NULL; and the state and
  confidence columns hold only the values the assets emit. For the regimes
  table it also checks that protocol_stress_score is NULL or within 0-100.

  Any hard failure raises RuntimeError listing every failure across the
  three tables, so the run fails and the reporting marts (which depend on
  this asset) do not build. When every check passes it writes one row per
  table with status 'passed'.

  TD-189 (2026-12-19): before, a failure was only written to this table as
  status 'failed', which nothing read; the asset sat on the duckdb-parquet
  connection only for its output table, which made Bruin's metadata push
  fail on every run (TD-187). It now runs on bigquery-default, as
  features.validate_protocol_daily_signals does.

depends:
  - intelligence.protocol_signal_regimes
  - intelligence.protocol_lag_relationships
  - intelligence.protocol_relationships

materialization:
  type: table
  strategy: create+replace
@bruin"""

from __future__ import annotations

import os
from datetime import datetime, timezone

import pandas as pd
from google.cloud import bigquery


PROJECT_ID = os.getenv(
    "GOOGLE_CLOUD_PROJECT",
    "encoded-joy-485413-k5"
)

REGIMES_TABLE = f"{PROJECT_ID}.intelligence.protocol_signal_regimes"
LAG_TABLE = f"{PROJECT_ID}.intelligence.protocol_lag_relationships"
RELATIONSHIPS_TABLE = f"{PROJECT_ID}.intelligence.protocol_relationships"

REGIME_PROTOCOL_STATES = (
    "NO_BLOCKING_STATE_MEASURABLE",
    "INSUFFICIENT_BASELINE",
    "LOW_SAMPLE",
    "ONSET_FROM_FLAT_BASELINE",
    "ISOLATED_SIGNAL",
    "ZERO_VARIANCE",
    "INVALID_STATISTICS",
    "SEVERE_ELEVATION",
    "ELEVATED",
    "BELOW_BASELINE",
    "NORMAL_RANGE",
)
REGIME_CONFIDENCE_LEVELS = ("HIGH", "MEDIUM", "LOW", "NOT_APPLICABLE")
INTELLIGENCE_STATES = (
    "NOT_MEASURABLE",
    "INSUFFICIENT_DATA",
    "COUPLED_PROTOCOL_ESCALATION",
    "ISOLATED_PROTOCOL_ESCALATION",
    "BELOW_BASELINE",
    "COUPLED_WITH_OTHER_PROTOCOL",
    "NO_ACTIVE_ESCALATION",
)
# The relationship_state values intelligence.protocol_lag_relationships emits.
LAG_RELATIONSHIP_STATES = (
    "INSUFFICIENT_DATA",
    "ZERO_VARIANCE",
    "LOW_QUALITY_WINDOW",
    "STRONG_POSITIVE",
    "MODERATE_POSITIVE",
    "STRONG_NEGATIVE",
    "MODERATE_NEGATIVE",
    "UNSTABLE",
    "WEAK_OR_NONE",
)


def _in_list(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _outside(column: str, values: tuple[str, ...]) -> str:
    """COUNTIF expression for rows whose column is NULL or outside the set."""
    return f"COUNTIF({column} IS NULL OR {column} NOT IN ({_in_list(values)}))"


# Each contract: id column, the columns the consumers read, and named
# "must be 0" counts (label -> SQL expression).
CONTRACTS = {
    REGIMES_TABLE: {
        "id_column": "regime_id",
        "required_columns": {
            "regime_id",
            "measurement_date",
            "country",
            "protocol",
            "protocol_state",
            "baseline_divergence_state",
            "confidence_level",
            "statistical_warning_flags",
            "intelligence_guardrail_config_json",
            "intelligence_version",
            "computed_at",
            # TD-189: columns the reporting marts and relationships read.
            "test_family",
            "asn",
            "observation_count",
            "protocol_stress_score",
            "regime_confidence",
            "blocking_signal_events",
        },
        "zero_counts": {
            "protocol_state_outside_accepted_set": _outside(
                "protocol_state", REGIME_PROTOCOL_STATES
            ),
            "confidence_level_outside_accepted_set": _outside(
                "confidence_level", REGIME_CONFIDENCE_LEVELS
            ),
            "protocol_stress_score_outside_0_100": (
                "COUNTIF(protocol_stress_score < 0 OR protocol_stress_score > 100)"
            ),
        },
    },
    LAG_TABLE: {
        "id_column": "lag_relationship_id",
        "required_columns": {
            "lag_relationship_id",
            "measurement_date",
            "country",
            "target_protocol",
            "driver_protocol",
            "lag_days",
            "guarded_lag_correlation",
            "relationship_state",
            "relationship_sample_count",
            "insufficient_sample_flag",
            "zero_variance_flag",
            "intelligence_guardrail_config_json",
            "intelligence_version",
            "computed_at",
        },
        "zero_counts": {
            "relationship_state_outside_accepted_set": _outside(
                "relationship_state", LAG_RELATIONSHIP_STATES
            ),
        },
    },
    RELATIONSHIPS_TABLE: {
        "id_column": "protocol_relationship_id",
        "required_columns": {
            "protocol_relationship_id",
            "measurement_date",
            "country",
            "protocol",
            "protocol_state",
            "intelligence_state",
            "final_confidence_level",
            "final_confidence_score",
            "statistical_warning_flags",
            "intelligence_version",
            "computed_at",
            # TD-189: columns reporting.asn_behavior_profile_mart reads.
            "test_family",
            "asn",
            "signal_rate",
            "strongest_driver_protocol",
            "strongest_driver_lag_days",
            "strongest_relationship_state",
        },
        "zero_counts": {
            "intelligence_state_outside_accepted_set": _outside(
                "intelligence_state", INTELLIGENCE_STATES
            ),
        },
    },
}


def _metrics_query(table_id: str, contract: dict) -> str:
    id_column = contract["id_column"]
    counts = ",\n  ".join(
        f"{expr} AS {label}" for label, expr in contract["zero_counts"].items()
    )
    return f"""
SELECT
  COUNT(*) AS row_count,
  COUNT(DISTINCT {id_column}) AS distinct_ids,
  COUNTIF({id_column} IS NULL) AS null_ids,
  {counts}
FROM `{table_id}`
"""


def _first_query_row_as_dict(client: bigquery.Client, query: str) -> dict[str, object]:
    rows = list(client.query(query).result())
    if not rows:
        raise RuntimeError("validation query returned no rows")
    row = rows[0]
    return {k: row[k] for k in row.keys()}


def hard_failures_for(contract: dict, metrics: dict[str, object]) -> list[str]:
    """Return the hard-failure labels for one table's metrics."""
    failures = []
    if int(metrics["row_count"]) != int(metrics["distinct_ids"]):
        failures.append(f"{contract['id_column']}_not_unique")
    if int(metrics["null_ids"]) > 0:
        failures.append(f"null_{contract['id_column']} ({int(metrics['null_ids'])} rows)")
    for label in contract["zero_counts"]:
        value = metrics.get(label)
        if value is not None and int(value) > 0:
            failures.append(f"{label} ({int(value)} rows)")
    return failures


def validate_table(
    client: bigquery.Client,
    table_id: str,
    contract: dict,
) -> tuple[list[str], dict[str, object] | None]:
    """Return (hard failures, metrics) for one table.

    When a required column is missing the metrics query is not run (it
    reads several of them); the missing list is the failure.
    """
    table = client.get_table(table_id)
    columns = {field.name for field in table.schema}
    missing = sorted(set(contract["required_columns"]) - columns)
    if missing:
        return [f"missing_columns={','.join(missing)}"], None

    metrics = _first_query_row_as_dict(client, _metrics_query(table_id, contract))
    return hard_failures_for(contract, metrics), metrics


def materialize() -> pd.DataFrame:
    client = bigquery.Client(project=PROJECT_ID)

    rows = []
    all_failures = []
    for table_id, contract in CONTRACTS.items():
        failures, metrics = validate_table(client, table_id, contract)
        if failures:
            all_failures.append(f"{table_id}: " + "; ".join(failures))
            continue
        rows.append(
            {
                "table_id": table_id,
                "status": "passed",
                "hard_failures": "",
                "row_count": int(metrics["row_count"]),
                "distinct_ids": int(metrics["distinct_ids"]),
                "validated_at": datetime.now(timezone.utc),
            }
        )

    if all_failures:
        raise RuntimeError(
            "OONI intelligence contracts failed validation: "
            + " | ".join(all_failures)
        )

    return pd.DataFrame(rows)
