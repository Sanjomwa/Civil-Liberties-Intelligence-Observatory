# components/trust.py

import pandas as pd
import streamlit as st

from core.constants import OONI_LAST_DAY
from core.periods import long_date


def render_trust_strip(
    reporting_version=None,
    feature_version=None,
    intelligence_version=None,
    snapshot_at=None,
    max_date=None
):

    with st.container():

        st.caption(
            f"""
Reporting: {reporting_version or "—"} |
Features: {feature_version or "—"} |
Intelligence: {intelligence_version or "—"} |
Snapshot: {snapshot_at or "—"} |
Data through: {max_date or "—"}
"""
        )


def insufficient_history_notice():

    st.warning(
        "Insufficient historical baseline for statistical reliability."
    )


def zero_variance_notice():

    st.info(
        "Signal variance too low for correlation inference."
    )


def synthetic_data_notice(sources):
    """
    TD-01: sources is a list of source names (e.g. ["Lumen"]) currently
    contributing synthetic/fabricated data to what's displayed. Callers
    gate this on a real per-row/per-date flag from the dataframe, not a
    hardcoded True -- it stops firing on its own once real data replaces
    the fabricated set.
    """

    if not sources:
        return

    joined = ", ".join(sources)

    st.warning(
        f"Contains fabricated data: {joined} figures on this page are "
        "synthetic (generated for development, not sourced from a real "
        "export) and should not be cited as evidence."
    )


# ============================================================
# TD-63: SOURCE ATTRIBUTION
# ============================================================
# Separate from synthetic_data_notice above: that discloses data
# *authenticity* (is this real or fabricated), this discloses source
# *provenance and license terms* (whose data this is, under what terms).
# Neither should be merged into the other.

ATTRIBUTION_SOURCES = {
    "OONI": {
        "name": "OONI (Open Observatory of Network Interference)",
        "url": "https://ooni.org",
        "license_name": "CC BY-NC-SA 4.0",
        "license_url": "https://creativecommons.org/licenses/by-nc-sa/4.0/",
    },
}


def _format_access_date(value):
    if value is None:
        return None

    ts = pd.Timestamp(value)

    if pd.isna(ts):
        return None

    return ts.strftime("%Y-%m-%d")


def csv_with_attribution(
    df, title, snapshot_at=None, range_text=None, notes=()
) -> bytes:
    """CSV bytes with '#'-prefixed attribution lines first (read with pandas.read_csv(..., comment='#')).

    `notes` are warnings that must travel with the file; they follow the title.
    """

    snapshot = _format_access_date(snapshot_at) if snapshot_at is not None else None
    downloaded = pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%d")

    header = [
        f"# {title}",
        *[f"# {note}" for note in notes],
        "# Source: OONI (Open Observatory of Network Interference), ooni.org, "
        "licensed CC BY-NC-SA 4.0 "
        "(https://creativecommons.org/licenses/by-nc-sa/4.0/). "
        "Changes: aggregated and classified by CLIO.",
        "# Cite: CLIO (Civil Liberties Intelligence Observatory), "
        "github.com/Sanjomwa/Civil-Liberties-Intelligence-Observatory. "
        "Non-commercial use only.",
        f"# Snapshot: {snapshot or 'not recorded'}; "
        f"range: {range_text or 'full history'}; downloaded: {downloaded}",
    ]

    body = df.to_csv(index=False)

    return ("\n".join(header) + "\n" + body).encode("utf-8")


def csv_download_button(
    df, title, slug, key, snapshot_at=None, range_text=None, notes=()
):
    """Download button wrapping csv_with_attribution; `key` must be unique per button."""

    st.download_button(
        label="Download CSV",
        data=csv_with_attribution(
            df, title, snapshot_at=snapshot_at, range_text=range_text, notes=notes
        ),
        file_name=f"clio_{slug}_{pd.Timestamp.now(tz='UTC'):%Y%m%d}.csv",
        mime="text/csv",
        key=key,
    )


def attribution_footer(sources, *snapshots):
    """
    TD-63 / ADR-0007: renders source attribution for OONI-derived data
    shown on this page, satisfying OONI's CC BY-NC-SA 4.0 Section 3(a)
    (attribution to the licensor, license name + link, indication of
    changes made to the licensed material -- CLIO's
    aggregation/classification is that indication).

    `sources` is a list that may contain "OONI"; any other
    value is ignored (e.g. Google Transparency Report attribution is a
    separate, not-yet-resolved question -- TD-64 -- and deliberately not
    claimed here). `snapshots` are the build times of the tables the page
    reads, one for each table, so the dates are real, not invented. A page
    that reads no table, or couldn't, passes none.
    """

    known = [s for s in sources if s in ATTRIBUTION_SOURCES]

    if not known:
        return

    # Real <a> tags, not markdown [text](url) syntax: this renders inside
    # a raw HTML wrapper div (for the .clio-attribution styling), and
    # Streamlit does not run markdown-link parsing on text already inside
    # an unsafe_allow_html block -- markdown syntax there would render as
    # literal, unparsed text instead of a link.
    parts = []

    for key in known:
        src = ATTRIBUTION_SOURCES[key]
        piece = f'<a href="{src["url"]}" target="_blank">{src["name"]}</a>'

        if "license_name" in src:
            piece += (
                f', licensed <a href="{src["license_url"]}" target="_blank">'
                f'{src["license_name"]}</a>'
            )

        parts.append(piece)

    segments = ["<b>Data attribution:</b> " + " · ".join(parts)]

    built = sorted({_format_access_date(value) for value in snapshots} - {None})
    data_end = f"Measurements end on {long_date(OONI_LAST_DAY)}."

    segments.append(
        f"Tables built: {' and '.join(built)}. {data_end}" if built else data_end
    )

    segments.append(
        "CLIO aggregates and classifies this data into attributed, "
        "confidence-qualified findings — it does not redistribute the "
        "underlying source datasets."
    )

    with st.container():
        if parts:
            st.markdown(
                f'<div class="clio-attribution">{" | ".join(segments)}</div>',
                unsafe_allow_html=True,
            )
