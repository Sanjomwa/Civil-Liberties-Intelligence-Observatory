# streamlit/services/marts.py

from __future__ import annotations

import logging

import streamlit as st

from core.constants import FEATURES, MARTS, REPORTING
from core.contracts import MartContractError, guard_dataframe_schema
from core.periods import months_touching, weeks_touching
from services.bq import DataUnavailable, run_query

log = logging.getLogger(__name__)


def _broken_contract(message):
    """Name the problem in the log; the page shows its one general message."""
    log.error("Broken data contract: %s", message)
    return DataUnavailable(message)


def _validate_mart_response(
    df,
    required_columns,
    dtype_hints=None,
    non_nullable=None,
    title="mart query",
):
    try:
        return guard_dataframe_schema(
            df,
            required_columns=required_columns,
            dtype_hints=dtype_hints,
            non_nullable=non_nullable,
            title=title,
        )
    except MartContractError as error:
        raise _broken_contract(error) from error


@st.cache_data(ttl=3600)
def get_ooni_weekly_signals(start_date, end_date):
    """TD-97: features.ooni_weekly_signals, grain week_start_date x
    test_name, Saturday-anchored weeks (ADR-0011). Two independently-tracked
    series -- anomalous_* (from int.ooni_measurement_verdicts) and blocked_*
    (from int.ooni_experiment_results) -- selected and returned side by side,
    never merged into one score, per ADR-0011's explicit non-merge rule.
    Returns every whole week that the range touches (TD-192).
    """
    first_week, last_day = weeks_touching(start_date, end_date)
    sql = f"""
        SELECT
            week_start_date,
            test_name,
            anomalous_count,
            anomalous_total_scored,
            blocked_count,
            blocked_total_observations,
            anomalous_rate,
            anomalous_zscore_12w,
            anomalous_sparse_baseline_flag,
            anomalous_low_sample_flag,
            blocked_rate,
            blocked_zscore_12w,
            blocked_sparse_baseline_flag,
            blocked_low_sample_flag,
            feature_version,
            computed_at
        FROM `{FEATURES}.ooni_weekly_signals`
        WHERE week_start_date BETWEEN DATE('{first_week}')
        AND DATE('{last_day}')
        ORDER BY week_start_date, test_name
    """

    df = run_query(sql)
    return _validate_mart_response(
        df,
        required_columns=[
            "week_start_date",
            "test_name",
            "anomalous_count",
            "anomalous_total_scored",
            "blocked_count",
            "blocked_total_observations",
            "anomalous_rate",
            "anomalous_zscore_12w",
            "anomalous_sparse_baseline_flag",
            "anomalous_low_sample_flag",
            "blocked_rate",
            "blocked_zscore_12w",
            "blocked_sparse_baseline_flag",
            "blocked_low_sample_flag",
            "feature_version",
            "computed_at",
        ],
        dtype_hints={
            "week_start_date": "datetime",
            "test_name": "string",
            # NULL, like the rates, when a week is missing from one series.
            "anomalous_count": "numeric",
            "anomalous_total_scored": "numeric",
            "blocked_count": "numeric",
            "blocked_total_observations": "numeric",
            "anomalous_rate": "numeric",
            "anomalous_zscore_12w": "numeric",
            "anomalous_sparse_baseline_flag": "any",
            "anomalous_low_sample_flag": "any",
            "blocked_rate": "numeric",
            "blocked_zscore_12w": "numeric",
            "blocked_sparse_baseline_flag": "any",
            "blocked_low_sample_flag": "any",
            "feature_version": "string",
            "computed_at": "datetime",
        },
        non_nullable=[
            "week_start_date",
            "test_name",
            "feature_version",
            "computed_at",
        ],
        title="get_ooni_weekly_signals",
    )


@st.cache_data(ttl=3600)
def get_protocol_regimes(start_date, end_date):
    sql = f"""
        SELECT
            date_key,
            protocol,
            protocol_stress_score,
            protocol_state,
            escalation_level,
            state_driving_family,
            escalated_networks,
            measured_networks,
            trend_state,
            anomaly_score,
            confidence_level,
            regime_confidence,
            severe_obs_share,
            elevated_obs_share,
            insufficient_obs_share,
            sample_quality_score,
            measurement_volume,
            observation_volume,
            reporting_version,
            feature_version,
            intelligence_version,
            snapshot_at
        FROM `{REPORTING}.mart_protocol_interference_trends`
        WHERE date_key BETWEEN DATE('{start_date}')
        AND DATE('{end_date}')
        ORDER BY date_key, protocol
    """

    df = run_query(sql)
    return _validate_mart_response(
        df,
        required_columns=[
            "date_key",
            "protocol",
            "protocol_stress_score",
            "protocol_state",
            "escalation_level",
            "state_driving_family",
            "escalated_networks",
            "measured_networks",
            "trend_state",
            "anomaly_score",
            "confidence_level",
            "regime_confidence",
            "severe_obs_share",
            "elevated_obs_share",
            "insufficient_obs_share",
            "sample_quality_score",
            "measurement_volume",
            "observation_volume",
            "reporting_version",
            "feature_version",
            "intelligence_version",
            "snapshot_at",
        ],
        dtype_hints={
            "date_key": "datetime",
            "protocol": "string",
            "protocol_stress_score": "numeric",
            "protocol_state": "string",
            # TD-189: SEVERE / ELEVATED on escalated and single-network
            # days, NULL otherwise.
            "escalation_level": "string",
            "state_driving_family": "string",
            # TD-189: networks in the driving family; never NULL.
            "escalated_networks": "numeric",
            "measured_networks": "numeric",
            "trend_state": "string",
            "anomaly_score": "numeric",
            "confidence_level": "string",
            "regime_confidence": "numeric",
            "severe_obs_share": "numeric",
            "elevated_obs_share": "numeric",
            "insufficient_obs_share": "numeric",
            "sample_quality_score": "numeric",
            "measurement_volume": "numeric",
            "observation_volume": "numeric",
            "reporting_version": "string",
            "feature_version": "string",
            "intelligence_version": "string",
            "snapshot_at": "datetime",
        },
        non_nullable=[
            "date_key",
            "protocol",
            "escalated_networks",
            "measured_networks",
            "reporting_version",
            "snapshot_at",
        ],
        title="get_protocol_regimes",
    )


@st.cache_data(ttl=3600)
def get_asn_behavior():
    sql = f"""
        SELECT
            CAST(asn AS STRING) AS asn,
            display_asn,
            dominant_protocol,
            blocking_signal_rate_per_1000,
            kenya_blocking_signal_rate_per_1000,
            rate_vs_kenya,
            observations_non_tcp,
            blocking_signals_non_tcp,
            blocking_signals_dnscheck,
            blocking_signals_app_tests,
            country_blocking_signals_dnscheck,
            country_blocking_signals_non_tcp,
            observed_days_non_tcp,
            evidence_sufficient,
            score_band,
            data_reliability_score,
            app_requests,
            app_requests_failed_not_counted,
            app_requests_failed_share,
            country_app_requests_failed_share,
            worst_week_app,
            worst_week_start_date,
            worst_week_requests,
            worst_week_failed_not_counted,
            avg_weighted_blocking,
            coverage_ratio,
            latest_protocol,
            latest_intelligence_state,
            latest_confidence_level,
            reporting_version,
            intelligence_version,
            snapshot_at
        FROM `{REPORTING}.asn_behavior_profile_mart`
        ORDER BY evidence_sufficient DESC, blocking_signal_rate_per_1000 DESC, asn
    """

    df = run_query(sql)
    validated = _validate_mart_response(
        df,
        required_columns=[
            "asn",
            "display_asn",
            "dominant_protocol",
            "blocking_signal_rate_per_1000",
            "kenya_blocking_signal_rate_per_1000",
            "rate_vs_kenya",
            "observations_non_tcp",
            "blocking_signals_non_tcp",
            "blocking_signals_dnscheck",
            "blocking_signals_app_tests",
            "country_blocking_signals_dnscheck",
            "country_blocking_signals_non_tcp",
            "observed_days_non_tcp",
            "evidence_sufficient",
            "score_band",
            "data_reliability_score",
            "app_requests",
            "app_requests_failed_not_counted",
            "app_requests_failed_share",
            "country_app_requests_failed_share",
            "worst_week_app",
            "worst_week_start_date",
            "worst_week_requests",
            "worst_week_failed_not_counted",
            "avg_weighted_blocking",
            "coverage_ratio",
            "latest_protocol",
            "latest_intelligence_state",
            "latest_confidence_level",
            "reporting_version",
            "intelligence_version",
            "snapshot_at",
        ],
        dtype_hints={
            "asn": "string",
            "display_asn": "string",
            "dominant_protocol": "string",
            "blocking_signal_rate_per_1000": "numeric",
            "kenya_blocking_signal_rate_per_1000": "numeric",
            "rate_vs_kenya": "numeric",
            "observations_non_tcp": "numeric",
            "blocking_signals_non_tcp": "numeric",
            # TD-192: dnscheck plus app tests is blocking_signals_non_tcp.
            "blocking_signals_dnscheck": "numeric",
            "blocking_signals_app_tests": "numeric",
            "country_blocking_signals_dnscheck": "numeric",
            "country_blocking_signals_non_tcp": "numeric",
            "observed_days_non_tcp": "numeric",
            "evidence_sufficient": "any",
            "score_band": "string",
            "data_reliability_score": "numeric",
            # TD-190: the worst_week_* columns are NULL when no week
            # qualifies, the share when there are no app requests.
            "app_requests": "numeric",
            "app_requests_failed_not_counted": "numeric",
            "app_requests_failed_share": "numeric",
            "country_app_requests_failed_share": "numeric",
            "worst_week_app": "string",
            "worst_week_start_date": "datetime",
            "worst_week_requests": "numeric",
            "worst_week_failed_not_counted": "numeric",
            "avg_weighted_blocking": "numeric",
            "coverage_ratio": "numeric",
            "latest_protocol": "string",
            "latest_intelligence_state": "string",
            "latest_confidence_level": "string",
            "reporting_version": "string",
            "intelligence_version": "string",
            "snapshot_at": "datetime",
        },
        non_nullable=[
            "asn",
            "display_asn",
            "score_band",
            "kenya_blocking_signal_rate_per_1000",
            "observations_non_tcp",
            "blocking_signals_non_tcp",
            "blocking_signals_dnscheck",
            "blocking_signals_app_tests",
            "observed_days_non_tcp",
            "country_blocking_signals_dnscheck",
            "country_blocking_signals_non_tcp",
            "app_requests",
            "app_requests_failed_not_counted",
            "country_app_requests_failed_share",
            "reporting_version",
            "snapshot_at",
        ],
        title="get_asn_behavior",
    )

    # TD-189 (ADR-0020): the rate may be NULL only on an ASN with no non-TCP
    # observations.
    if not validated.empty:
        bad_rate = validated["blocking_signal_rate_per_1000"].isna() & (
            validated["observations_non_tcp"] != 0
        )
        if bad_rate.any():
            raise _broken_contract(
                "get_asn_behavior contains null blocking_signal_rate_per_1000 "
                f"on {int(bad_rate.sum())} rows with non-TCP observations"
            )

    return validated


@st.cache_data(ttl=3600)
def get_protocol_blocking_summary(start_date, end_date):
    """marts.fact_protocol_blocking_summary (TD-51): the one asset in the
    pipeline where per-app (test_name) attribution survives uncoarsened,
    alongside protocol layer, at monthly grain. Has no reporting_version /
    intelligence_version (it's a marts.facts table, not a reporting mart) --
    callers should pass its own extracted_at to render_trust_strip instead.
    Returns every whole month that the range touches (TD-192).
    """
    first_month, last_day = months_touching(start_date, end_date)
    sql = f"""
        SELECT
            month_date,
            test_name,
            protocol,
            total_experiment_results,
            blocking_signal_count,
            dns_blocking_events,
            tcp_blocking_events,
            tls_blocking_events,
            http_blocking_events,
            high_confidence_events,
            medium_confidence_events,
            low_confidence_events,
            blocking_signal_rate,
            protocol_interference_intensity,
            extracted_at
        FROM `{MARTS}.fact_protocol_blocking_summary`
        WHERE month_date BETWEEN DATE('{first_month}')
        AND DATE('{last_day}')
        ORDER BY month_date, test_name, protocol
    """

    df = run_query(sql)
    return _validate_mart_response(
        df,
        required_columns=[
            "month_date",
            "test_name",
            "protocol",
            "total_experiment_results",
            "blocking_signal_count",
            "dns_blocking_events",
            "tcp_blocking_events",
            "tls_blocking_events",
            "http_blocking_events",
            "high_confidence_events",
            "medium_confidence_events",
            "low_confidence_events",
            "blocking_signal_rate",
            "protocol_interference_intensity",
            "extracted_at",
        ],
        dtype_hints={
            "month_date": "datetime",
            "test_name": "string",
            "protocol": "string",
            "total_experiment_results": "numeric",
            "blocking_signal_count": "numeric",
            "dns_blocking_events": "numeric",
            "tcp_blocking_events": "numeric",
            "tls_blocking_events": "numeric",
            "http_blocking_events": "numeric",
            "high_confidence_events": "numeric",
            "medium_confidence_events": "numeric",
            "low_confidence_events": "numeric",
            "blocking_signal_rate": "numeric",
            "protocol_interference_intensity": "numeric",
            "extracted_at": "datetime",
        },
        non_nullable=[
            "month_date",
            "test_name",
            "protocol",
            "extracted_at",
        ],
        title="get_protocol_blocking_summary",
    )
