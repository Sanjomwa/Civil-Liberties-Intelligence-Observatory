"""Reusable Streamlit chart helpers."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go


def whole_weeks(frame: pd.DataFrame) -> pd.DataFrame:
    """The frame with an empty row for each week missing between its first and last."""
    weeks = frame.assign(week_start_date=pd.to_datetime(frame["week_start_date"]))
    every_week = pd.date_range(
        weeks["week_start_date"].min(), weeks["week_start_date"].max(), freq="7D"
    )
    return (
        weeks.set_index("week_start_date")
        .reindex(every_week)
        .rename_axis("week_start_date")
        .reset_index()
    )


def without_neighbours(values: pd.Series) -> list[bool]:
    """True where a value has no value directly before or after it."""
    present = values.notna()
    before = present.shift(1, fill_value=False)
    after = present.shift(-1, fill_value=False)
    return (present & ~before & ~after).tolist()


# (Smallest distance between gridlines, decimals of a percentage it needs.)
# Plotly puts gridlines 1, 2 or 5 times a power of ten apart.
_PERCENT_DECIMALS = [(1e-2, 0), (1e-3, 1), (1e-4, 2), (1e-5, 3), (0, 4)]


def percent_axis() -> dict:
    """Axis settings with enough decimals that no two gridlines read the same.

    The format follows the distance between gridlines, so it also holds when
    the reader zooms in.
    """
    stops = []
    upper = None
    for lower, decimals in _PERCENT_DECIMALS:
        # A little below the round number: distances come with float noise.
        low = lower * 0.999
        stops.append(dict(dtickrange=[low, upper], value=f".{decimals}%"))
        upper = low
    # "tozero": a share can't be negative, so neither can its axis.
    return dict(tickformat=".2%", tickformatstops=stops, rangemode="tozero")


def add_threshold_lines(
    fig: go.Figure,
    values: list[float],
    *,
    labels: list[str | None] | None = None,
    opacity: float | list[float] = 0.45,
    line_dash: str = "dot",
    colors: list[str | None] | None = None,
) -> go.Figure:
    """Add horizontal reference lines to a Plotly figure.

    TD-99 (F3): extended with per-line `labels`/`opacity` (both optional,
    defaulting to the original no-label/single-opacity behavior) when this
    helper was actually adopted -- the real call sites it was built for
    (regime pressure-level thresholds, correlation strength thresholds) all
    need a distinct annotation per line and, in one case, a distinct
    opacity per line; the original signature couldn't express either.

    TD-118: added per-line `colors` (optional, defaulting to `None` --
    Plotly's own default line color) since opacity alone wasn't a strong
    enough visual distinction between adjacent threshold lines.
    """

    for i, value in enumerate(values):
        label = labels[i] if labels else None
        line_opacity = opacity[i] if isinstance(opacity, list) else opacity
        line_color = colors[i] if colors else None
        fig.add_hline(
            y=value,
            opacity=line_opacity,
            line_dash=line_dash,
            line_color=line_color,
            annotation_text=label,
        )

    return fig
