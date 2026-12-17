"""@bruin
name: features.validate_protocol_daily_signals
type: python
image: python:3.12
connection: bigquery-default

tags:
  - validation
  - features_bq
  - dataset_ooni

description: |
  Validates the features.protocol_daily_signals contract in BigQuery.
  Avoids pandas to_dataframe() on query results (no db-dtypes in Codespaces).

  TD-188 (2026-12-17): any hard failure now raises RuntimeError, so the run
  fails and the assets that read features.protocol_daily_signals (they all
  depend on this asset) do not build. Before, a failure was only written
  to this one-row table as status='failed', which nothing read. Also checks
  the columns those consumers read, value ranges, the v4 feature_version,
  that onset_from_flat_flag implies zero_variance_flag, and that no TCP row
  carries a blocking signal (intelligence.protocol_signal_regimes labels all
  TCP rows NO_BLOCKING_STATE_MEASURABLE on that premise).

depends:
  - features.protocol_daily_signals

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
TABLE_ID = f"{PROJECT_ID}.features.protocol_daily_signals"
EXPECTED_FEATURE_VERSION = "protocol_daily_signals_v4"

REQUIRED_COLUMNS = {
    "feature_id",
    "measurement_date",
    "country",
    "protocol",
    "test_family",
    "asn",
    "feature_grain",
    "measurement_count",
    "observation_count",
    "signal_rate",
    "baseline_signal_stddev_effective",
    "signal_zscore_30d",
    "anomaly_score",
    "sample_quality_score",
    "low_sample_flag",
    "sparse_window_flag",
    "zero_variance_flag",
    "guardrail_config_json",
    "feature_version",
    "computed_at",
    # TD-188: columns the downstream assets read.
    "high_unknown_flag",
    "coverage_score",
    "baseline_days_30d",
    "signal_delta_30d",
    "confidence_weighted_interference",
    "network_name",
    "unknown_rate",
    "down_rate",
    "blocked_events",
    "blocked_rate_observation_weighted",
    "baseline_signal_rate_30d",
    "baseline_signal_stddev_30d",
    "blocking_signal_events",
    "unknown_rate_for_flags",
    "onset_from_flat_flag",
}

METRICS_QUERY = f"""
SELECT
  COUNT(*) AS row_count,
  COUNT(DISTINCT feature_id) AS distinct_feature_ids,
  COUNTIF(feature_id IS NULL) AS null_feature_ids,
  COUNTIF(measurement_date IS NULL) AS null_dates,
  COUNTIF(country IS NULL) AS null_countries,
  COUNTIF(protocol IS NULL) AS null_protocols,
  COUNTIF(signal_rate < 0 OR signal_rate > 1) AS invalid_signal_rates,
  COUNTIF(sample_quality_score < 0 OR sample_quality_score > 1) AS invalid_quality_scores,
  COUNTIF(coverage_score < 0 OR coverage_score > 1) AS invalid_coverage_scores,
  COUNTIF(unknown_rate < 0 OR unknown_rate > 1) AS invalid_unknown_rates,
  COUNTIF(down_rate < 0 OR down_rate > 1) AS invalid_down_rates,
  COUNTIF(unknown_rate_for_flags < 0 OR unknown_rate_for_flags > 1) AS invalid_unknown_rates_for_flags,
  COUNTIF(feature_version IS NULL OR feature_version != '{EXPECTED_FEATURE_VERSION}') AS unexpected_feature_versions,
  COUNTIF(onset_from_flat_flag AND NOT zero_variance_flag) AS onset_without_zero_variance,
  COUNTIF(protocol = 'tcp' AND blocking_signal_events > 0) AS tcp_blocking_signal_rows,
  COUNTIF(low_sample_flag) AS low_sample_rows,
  COUNTIF(sparse_window_flag) AS sparse_window_rows,
  COUNTIF(zero_variance_flag) AS zero_variance_rows,
  COUNTIF(baseline_signal_stddev_effective IS NULL) AS null_effective_stddev,
  COUNTIF(baseline_signal_stddev_effective <= 0) AS nonpositive_effective_stddev,
  COUNTIF(signal_zscore_30d IS NULL) AS null_zscore_rows,
  COUNTIF(anomaly_score IS NULL) AS null_anomaly_rows
FROM `{TABLE_ID}`
"""

# metric name -> hard-failure label, for every "must be 0" count.
_ZERO_COUNT_FAILURES = {
    "null_feature_ids": "null_feature_ids",
    "null_dates": "null_dates",
    "null_countries": "null_countries",
    "null_protocols": "null_protocols",
    "invalid_signal_rates": "invalid_signal_rates",
    "invalid_quality_scores": "invalid_quality_scores",
    "invalid_coverage_scores": "coverage_score_outside_0_1",
    "invalid_unknown_rates": "unknown_rate_outside_0_1",
    "invalid_down_rates": "down_rate_outside_0_1",
    "invalid_unknown_rates_for_flags": "unknown_rate_for_flags_outside_0_1",
    "unexpected_feature_versions": f"feature_version_not_{EXPECTED_FEATURE_VERSION}",
    "onset_without_zero_variance": "onset_from_flat_flag_without_zero_variance_flag",
    "tcp_blocking_signal_rows": (
        "tcp_rows_with_blocking_signal_events: the regimes' "
        "NO_BLOCKING_STATE_MEASURABLE label for TCP would be false; revisit it"
    ),
    "null_effective_stddev": "null_baseline_signal_stddev_effective",
    "nonpositive_effective_stddev": "nonpositive_baseline_signal_stddev_effective",
}


def _first_query_row_as_dict(client: bigquery.Client, query: str) -> dict[str, object]:
    rows = list(client.query(query).result())
    if not rows:
        raise RuntimeError("validation query returned no rows")
    row = rows[0]
    return {k: row[k] for k in row.keys()}


def hard_failures_for(metrics: dict[str, object], missing_columns: list[str]) -> list[str]:
    """Return the hard-failure labels for one set of table metrics.

    A metric that is absent (e.g. because its column is missing and the
    query could not compute it) is not reported twice: the missing column
    already fails.
    """
    failures = []
    if missing_columns:
        failures.append(f"missing_columns={','.join(missing_columns)}")
    if int(metrics["row_count"]) != int(metrics["distinct_feature_ids"]):
        failures.append("feature_id_not_unique")
    for metric, label in _ZERO_COUNT_FAILURES.items():
        value = metrics.get(metric)
        if value is not None and int(value) > 0:
            failures.append(f"{label} ({int(value)} rows)")
    return failures


def materialize() -> pd.DataFrame:
    client = bigquery.Client(project=PROJECT_ID)
    table = client.get_table(TABLE_ID)
    columns = {field.name for field in table.schema}
    missing_columns = sorted(REQUIRED_COLUMNS - columns)
    if missing_columns:
        # The metrics query reads several required columns; fail with the
        # missing list rather than a BigQuery "unrecognized name" error.
        raise RuntimeError(
            f"{TABLE_ID} failed validation: "
            f"missing_columns={','.join(missing_columns)}"
        )

    metrics = _first_query_row_as_dict(client, METRICS_QUERY)
    hard_failures = hard_failures_for(metrics, missing_columns)
    if hard_failures:
        raise RuntimeError(
            f"{TABLE_ID} failed validation: " + "; ".join(hard_failures)
        )

    return pd.DataFrame(
        [
            {
                "table_id": TABLE_ID,
                "status": "passed",
                "hard_failures": "",
                "row_count": int(metrics["row_count"]),
                "distinct_feature_ids": int(metrics["distinct_feature_ids"]),
                "low_sample_rows": int(metrics["low_sample_rows"]),
                "sparse_window_rows": int(metrics["sparse_window_rows"]),
                "zero_variance_rows": int(metrics["zero_variance_rows"]),
                "null_zscore_rows": int(metrics["null_zscore_rows"]),
                "null_anomaly_rows": int(metrics["null_anomaly_rows"]),
                "validated_at": datetime.now(timezone.utc),
            }
        ]
    )
