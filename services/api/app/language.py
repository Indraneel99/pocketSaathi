import logging

from app.sarvam import SarvamError, get_sarvam, normalize_language

log = logging.getLogger(__name__)

LANGUAGE_NAMES = {"en-IN": "English", "hi-IN": "Hindi", "te-IN": "Telugu", "ta-IN": "Tamil"}

_SCRIPT_RANGES = {
    "hi-IN": (0x0900, 0x097F),
    "te-IN": (0x0C00, 0x0C7F),
    "ta-IN": (0x0B80, 0x0BFF),
}


def script_language(text: str) -> str | None:
    """Language from native script, or None for Latin/other text."""
    counts = dict.fromkeys(_SCRIPT_RANGES, 0)
    for ch in text:
        cp = ord(ch)
        for lang, (lo, hi) in _SCRIPT_RANGES.items():
            if lo <= cp <= hi:
                counts[lang] += 1
    lang, n = max(counts.items(), key=lambda kv: kv[1])
    return lang if n >= 2 else None


async def detect_language(text: str, fallback: str) -> str:
    """Script fast path; Latin text (English or romanised Indic) goes to Sarvam text-lid."""
    lang = script_language(text)
    if lang:
        return lang
    if sum(ch.isalpha() for ch in text) < 3:
        return fallback
    try:
        code, _ = await get_sarvam().identify_language(text)
    except SarvamError as e:
        log.warning("Language detection failed, using %s: %s", fallback, e)
        return fallback
    return normalize_language(code, fallback)
