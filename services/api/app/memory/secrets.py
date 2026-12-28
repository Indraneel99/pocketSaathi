"""Strip secrets before a fact is stored or logged.

Postal PIN codes (6 digits) are kept: they are addresses, not login secrets.
OTP scrubbing therefore requires an OTP / verification-code cue.
"""

from __future__ import annotations

import re

# 13-19 digit card numbers, optional spaces or dashes.
_CARD = re.compile(r"\b(?:\d[ -]*?){13,19}\b")
_CVV = re.compile(r"\b(?:cvv|cvc|cid)\b[:\s-]*\d{3,4}\b", re.IGNORECASE)
_OTP = re.compile(
    r"\b(?:otp|one[- ]time(?: password| code)?|verification code|login code)\b(?:\s+(?:is|code))?\s*[:\-]?\s*\d{4,8}\b",
    re.IGNORECASE,
)
_PASSWORD = re.compile(
    r"\b(?:password|passwd|pwd)\b\s*(?:is|:|=)\s*\S+",
    re.IGNORECASE,
)
_TOKEN = re.compile(
    r"\b(?:bearer\s+[a-z0-9._\-]+|ya29\.[a-z0-9._\-]+|1//[a-z0-9_\-]+)\b",
    re.IGNORECASE,
)
_SECRET_ONLY = re.compile(
    r"^(?:otp|password|card|cvv|token|secret).*$",
    re.IGNORECASE,
)


def scrub_secrets(text: str) -> str:
    """Replace secret values with a placeholder. Does not log the original text."""
    cleaned = _CARD.sub("[card withheld]", text or "")
    cleaned = _CVV.sub("[cvv withheld]", cleaned)
    cleaned = _OTP.sub("[otp withheld]", cleaned)
    cleaned = _PASSWORD.sub("[password withheld]", cleaned)
    cleaned = _TOKEN.sub("[token withheld]", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def looks_like_secret(text: str) -> bool:
    """True when the whole fact is a secret and nothing durable remains."""
    scrubbed = scrub_secrets(text)
    if not scrubbed:
        return True
    if scrubbed != (text or "").strip() and _SECRET_ONLY.match(scrubbed):
        return True
    leftover = re.sub(r"\[(?:card|cvv|otp|password|token) withheld\]", "", scrubbed).strip(" .,:;-")
    return not leftover
