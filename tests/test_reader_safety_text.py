"""Reader-safety text pass (2026-12-20): static checks of page text.

Reads the Streamlit page sources as text; no BigQuery, no Streamlit run.
"""

from pathlib import Path

STREAMLIT_DIR = Path(__file__).resolve().parents[1] / "streamlit"
METHODOLOGY = STREAMLIT_DIR / "pages" / "methodology_statistical_guardrails.py"
WELCOME = STREAMLIT_DIR / "pages" / "welcome.py"
APP = STREAMLIT_DIR / "app.py"
ASN_PAGE = STREAMLIT_DIR / "pages" / "asn_behavioral_intelligence.py"


def test_retired_methodology_sections_removed():
    text = METHODOLOGY.read_text()
    for heading in (
        "Confidence Weighting Logic",
        "Variance Protection Rules",
        "Correlation Alignment States",
        "Correlation Strength: Historical Track Record",
    ):
        assert heading not in text, heading


def test_new_methodology_sections_present():
    text = METHODOLOGY.read_text()
    for heading in (
        "Using CLIO findings",
        "How the confidence badge is decided",
        "Corrections and rule changes",
    ):
        assert heading in text, heading


def test_methodology_keeps_guardrail_and_regime_tables():
    text = METHODOLOGY.read_text()
    assert "Minimum blocking-signal observations for ELEVATED / SEVERE" in text
    assert 'st.subheader("Protocol Regime Classification")' in text


def test_welcome_has_no_responsible_use_pointer():
    text = WELCOME.read_text()
    assert "Responsible Use\" guidance" not in text
    assert "Responsible Use' guidance" not in text
    assert "'Using CLIO findings' section" in text


def test_nav_title_renamed():
    text = APP.read_text()
    assert 'title="Weekly Signal by App"' in text
    assert "National Stress Observatory" not in text


def test_asn_label_map_states_the_ratio():
    # TD-190: the ELEVATED band still must not read as the regime state
    # ELEVATED; its label, like the others, is now the ratio itself.
    text = ASN_PAGE.read_text()
    assert '"ELEVATED": "2–5× the Kenya rate"' in text
    assert "Elevated (2–5× Kenya rate)" not in text
    assert "Above average" not in text
