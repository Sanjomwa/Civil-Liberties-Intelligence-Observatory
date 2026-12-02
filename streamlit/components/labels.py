"""Display labels for mart values that can legitimately be NULL."""

import pandas as pd

# TD-166 (2026-12-02): asn_behavior_profile_mart.dominant_protocol is NULL
# when no protocol on the ASN ever showed a signal (every protocol's average
# signal_rate is 0), so no protocol is "dominant". Show that as a reading,
# not as a blank, "None" or an error.
NO_SIGNAL_PROTOCOL_LABEL = "None (no signal observed)"


def protocol_label(value) -> str:
    """Return the protocol name, or the no-signal label when it is NULL."""
    if value is None or pd.isna(value):
        return NO_SIGNAL_PROTOCOL_LABEL
    return str(value)
