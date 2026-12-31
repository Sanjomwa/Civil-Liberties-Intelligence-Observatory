# services/bq.py

"""
Centralized BigQuery client + cached query execution.
"""

from __future__ import annotations

import logging
from typing import Any

import pandas as pd
import streamlit as st
from google.cloud import bigquery
from google.oauth2 import service_account

from core.config import PROJECT_ID

log = logging.getLogger(__name__)


class DataUnavailable(Exception):
    """A query failed or broke its contract; the details are in the log."""


def _get_streamlit_service_account_info() -> dict[str, Any] | None:
    """Return Streamlit Cloud service-account credentials when configured."""

    try:
        service_account_info = st.secrets["gcp_service_account"]
    except (KeyError, FileNotFoundError):
        return None
    except Exception:
        return None

    if not service_account_info:
        return None

    return dict(service_account_info)


@st.cache_resource
def get_client() -> bigquery.Client:
    service_account_info = _get_streamlit_service_account_info()

    if service_account_info:
        credentials = service_account.Credentials.from_service_account_info(
            service_account_info
        )
        return bigquery.Client(project=PROJECT_ID, credentials=credentials)

    return bigquery.Client(project=PROJECT_ID)


def _normalize_bigquery_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize BigQuery extension dtypes that confuse dashboard contracts."""

    if df.empty:
        return df

    normalized = df.copy()

    for column in normalized.columns:
        lower_name = column.lower()
        dtype_name = str(normalized[column].dtype).lower()

        if (
            lower_name.endswith("_date")
            or lower_name == "date_key"
            or "dbdate" in dtype_name
        ):
            normalized[column] = pd.to_datetime(
                normalized[column], errors="coerce"
            )

        if (
            lower_name.endswith("_at")
            or lower_name.endswith("_timestamp")
            or "timestamp" in dtype_name
        ):
            normalized[column] = pd.to_datetime(
                normalized[column], errors="coerce"
            )

    return normalized


@st.cache_data(ttl=3600, show_spinner=False)
def run_query(query: str) -> pd.DataFrame:
    """The query's rows, cached for an hour.

    A failure is logged in full and raised as DataUnavailable. Streamlit
    doesn't cache a call that raises, so the next visitor's page asks again.
    """
    try:
        df = get_client().query(query).to_dataframe()
        return _normalize_bigquery_dataframe(df)
    except Exception as exc:
        log.exception("BigQuery query failed:\n%s", query)
        raise DataUnavailable from exc
