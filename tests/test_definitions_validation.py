"""2026-12-21 (UI review package C): static checks on the Methodology page's
"Definitions for reproduction" and "Validation status" sections, the split
regime table and the guardrail table. Offline: reads the page source only.
"""
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
METHODOLOGY = (
    REPO_ROOT / "streamlit" / "pages" / "methodology_statistical_guardrails.py"
)


def _text():
    return METHODOLOGY.read_text()


def test_new_sections_present():
    text = _text()
    assert 'st.subheader("Definitions for reproduction")' in text
    assert 'st.expander("Formulas, thresholds and sources")' in text
    assert 'st.subheader("Validation status")' in text
    assert "**Checked against an outside reference**" in text
    assert "**Not independently validated**" in text


def test_sections_in_order():
    text = _text()
    badge = text.index('st.subheader("How the confidence badge is decided")')
    definitions = text.index('st.subheader("Definitions for reproduction")')
    validation = text.index('st.subheader("Validation status")')
    corrections = text.index('st.subheader("Corrections and rule changes")')
    assert badge < definitions < validation < corrections


def test_definitions_opening_sentence_is_the_approved_one():
    assert (
        "Each definition below gives the formula, the thresholds with their "
        "units, and the source file in the public repository. Values are "
        "those of the pipeline as published; if they change, this section "
        "and 'Corrections and rule changes' are updated together."
    ) in _text()


def test_regime_table_split_into_two_levels():
    text = _text()
    assert 'st.subheader("Protocol Regime Classification")' in text
    assert (
        "Protocol-day states (national, shown on Protocol Intelligence)"
        in text
    )
    assert (
        "Network-day labels (one network on one day; they feed the national "
        "state)" in text
    )
    assert "Defensive; no row reaches it" in text
    # The note under the tables is split across source lines.
    assert "The same names (for example ELEVATED) are used at both levels; a" in text
    assert "protocol-day is ELEVATED or SEVERE only when two or more networks are" in text


def test_guardrail_row_without_live_source_removed():
    text = _text()
    assert "18+" not in text
    assert "Minimum rolling observations" not in text
    assert "stddev > 0" not in text


def test_early_onset_paragraph_present():
    assert (
        "**Onsets early in the data.** The data begins on 1 June 2023; "
        "earlier OONI measurements were not ingested. A first rise from a "
        "flat history in June or July 2023 is therefore measured against at "
        "most the weeks since the data began, not against the network's full "
        "history. For example, the peak stress of 100 on 29 June 2023 (http) "
        "is one network's onset against a 28-day history that starts on the "
        "data's first day."
    ) in _text()


def test_validation_closing_sentence_is_the_approved_one():
    assert (
        "Internal consistency checks (row counts, before-and-after "
        "comparisons, contract tests) confirm that the pipeline does what its "
        "code says; they do not show that its thresholds are right."
    ) in _text()


def test_tls_fallback_sentence_and_no_87():
    text = _text()
    assert (
        "The August and November figures (80 and 90 of 361) come from "
        "different checks: the first traced disagreements to OONI's "
        "known-bad-probe rules as they stood in August 2026, the second "
        "applies OONI's current zero-accuracy rules (ADR-0017)."
    ) in text
    assert "87 of" not in text


def test_new_sections_name_no_asn():
    text = _text()
    start = text.index('st.subheader("Definitions for reproduction")')
    end = text.index('st.subheader("Corrections and rule changes")')
    assert not re.search(r"\bAS\d+", text[start:end])


def test_package_c_text_fixes():
    text = _text()
    assert "Those were later excluded" not in text
    assert "which now exclude 90 of the 361" in text
    assert "Line numbers refer to commit 6c0bb3f" in text
    assert "these 80 measurements" not in text
    assert "the day's rate more than 1e-9 from the 30-day baseline" in text
