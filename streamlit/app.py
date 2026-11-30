# app.py
#
# Thin st.navigation entrypoint. Page content lives in pages/*.py; each page
# owns its title/icon via st.Page() below rather than its own
# st.set_page_config() call (Streamlit only allows one call per run).

import streamlit as st

st.set_page_config(
    page_title="CLIO — Civil Liberties Intelligence Observatory",
    page_icon="🛰️",
    layout="wide",
)

# The three former ACLED-based pages were archived to
# Archive/acled-pipeline/streamlit/pages/ in November 2026 and are not listed.
pages = st.navigation([
    st.Page("pages/welcome.py", title="Welcome", icon="🛰️", default=True),
    st.Page("pages/national_stress_observatory.py", title="National Stress Observatory", icon="📈"),
    st.Page("pages/protocol_intelligence.py", title="Protocol Intelligence", icon="🔗"),
    st.Page("pages/asn_behavioral_intelligence.py", title="Network Measurement Profiles (ASN)", icon="🧬"),
    st.Page("pages/methodology_statistical_guardrails.py", title="Methodology & Statistical Guardrails", icon="🧠"),
])

pages.run()
