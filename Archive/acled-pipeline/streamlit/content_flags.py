# streamlit/content_flags.py
#
# Content switches for the public dashboard.
#
# ACLED_CONTENT_ENABLED (2026-11, item 48): ACLED-based pages, sections and
# queries were switched off in November 2026; CLIO no longer uses ACLED data. With
# the flag False, ACLED-derived pages are not listed in st.navigation (so
# their URLs do not route), ACLED-derived page sections do not render, and
# the ACLED-derived query functions in services/marts.py return an empty
# DataFrame without running a query. Do not set this to True without the
# project owner's decision.

ACLED_CONTENT_ENABLED = False

ACLED_WITHDRAWN_NOTICE = (
    "ACLED-based content was withdrawn in November 2026. CLIO no longer "
    "uses ACLED data."
)
