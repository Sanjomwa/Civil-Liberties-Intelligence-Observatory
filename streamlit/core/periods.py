"""Whole weeks and months that a chosen date range touches (TD-192).

The weekly and the per-app tables hold whole weeks and whole months. A range
that starts or ends inside one still has data in it, so the queries ask for
every week or month that the range touches, and the page says which days the
result covers.
"""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from core.constants import OONI_FIRST_DAY, OONI_LAST_DAY


def week_start(day: date) -> date:
    """The Saturday on or before day, as DATE_TRUNC(day, WEEK(SATURDAY))."""
    return day - timedelta(days=(day.weekday() - 5) % 7)


def month_start(day: date) -> date:
    return day.replace(day=1)


def _touched(start: date, end: date, floor) -> tuple[date, date]:
    first = max(start, OONI_FIRST_DAY)
    last = min(end, OONI_LAST_DAY)
    # A range outside the data stays reversed here, so that BETWEEN finds
    # nothing; rounding it down could reach the week the data starts in.
    return (floor(first) if first <= last else first, last)


def weeks_touching(start: date, end: date) -> tuple[date, date]:
    """Bounds for week_start_date BETWEEN: every week with data in the range."""
    return _touched(start, end, week_start)


def months_touching(start: date, end: date) -> tuple[date, date]:
    """Bounds for month_date BETWEEN: every month with data in the range."""
    return _touched(start, end, month_start)


def week_days(week_start_date) -> tuple[date, date]:
    """First and last day of data in a week; the outer weeks are cut short."""
    first = pd.Timestamp(week_start_date).date()
    return (
        max(first, OONI_FIRST_DAY),
        min(first + timedelta(days=6), OONI_LAST_DAY),
    )


def month_end(month_date) -> date:
    return (pd.Timestamp(month_date) + pd.offsets.MonthEnd(0)).date()


def long_date(day: date) -> str:
    return f"{day.day} {day:%B %Y}"


def day_span(first: date, last: date) -> str:
    """'16–22 November 2024', with only as much repeated as is needed."""
    if first == last:
        return long_date(last)
    if (first.year, first.month) == (last.year, last.month):
        return f"{first.day}–{long_date(last)}"
    if first.year == last.year:
        return f"{first.day} {first:%B} – {long_date(last)}"
    return f"{long_date(first)} – {long_date(last)}"


def covers_note(panel: str, first: date, last: date, start: date, end: date):
    """The real period in bold when it isn't the chosen one, otherwise None."""
    if (first, last) == (start, end):
        return None
    beyond = first < start or last > end
    tail = ", not only the dates you chose" if beyond else ""
    return f"**{panel} covers {long_date(first)} – {long_date(last)}{tail}.**"
