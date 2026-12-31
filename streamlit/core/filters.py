# core/filters.py

from datetime import date

import streamlit as st

from core.state import init_state

START_AFTER_END = "The start date is after the end date."


def _keep_choice(name):
    chosen = st.session_state[f"{name}_box"]
    if isinstance(chosen, date):
        st.session_state[name] = chosen


def date_box(label, name, **limits):
    """A date box whose value is kept in st.session_state[name].

    Streamlit forgets a widget's value when the reader goes to another page,
    so the choice is stored under its own name and put back before the box is
    drawn. The box has a fixed key: without one, a changed default makes a
    new box, and the reader's next change is lost.
    """
    st.session_state[f"{name}_box"] = st.session_state[name]
    st.date_input(
        label,
        key=f"{name}_box",
        on_change=_keep_choice,
        args=(name,),
        **limits,
    )


def render_sidebar(show_date_filter=True):
    """
    TD-99 (F6): show_date_filter=False for pages whose data has no date
    dimension (ASN Behavioral Intelligence's asn_behavior_profile_mart is a
    full-history snapshot per TD-02; Methodology & Statistical Guardrails
    never queries a date-filtered mart) -- those pages were previously
    showing Start/End date controls that silently did nothing, with no
    indication to the visitor that the control had no effect.
    """

    init_state()

    with st.sidebar:

        st.title("Observatory Controls")

        st.divider()

        if show_date_filter:

            date_box("Start date", "start_date")
            date_box("End date", "end_date")

            st.divider()

            st.caption(
                "Global filters persist across pages."
            )

        else:

            st.caption(
                "This page's data has no date dimension -- the date filter "
                "used on other pages does not apply here."
            )


def range_is_valid() -> bool:
    """False, with a message on the page, when the start is after the end."""
    if st.session_state.start_date > st.session_state.end_date:
        st.warning(START_AFTER_END)
        return False
    return True
