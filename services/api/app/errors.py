"""User-facing failure messages and recovery paths (F041).

Raw Sarvam, Google and Docker errors stay in logs. Chat replies, HTTP details and
computer status use these localized strings so the UI never shows a stack or API body.
"""

from __future__ import annotations

from typing import Literal

from app.auth.google import GoogleReconnectRequired, GoogleTimeoutError
from app.sarvam import OutOfCreditsError, RateLimitedError, SarvamAuthError, SarvamError

ErrorKind = Literal[
    "out_of_credits",
    "bad_key",
    "rate_limited",
    "timeout",
    "google_reconnect",
    "computer",
    "model",
    "internal",
    "stuck",
]
Recovery = Literal["retry", "google", "computer"]

MESSAGES: dict[ErrorKind, dict[str, str]] = {
    "out_of_credits": {
        "en-IN": "Sarvam credits have run out, so I cannot reply right now. Please try again later.",
        "hi-IN": "Sarvam क्रेडिट खत्म हो गए हैं, इसलिए मैं अभी जवाब नहीं दे सकता। कृपया बाद में फिर कोशिश करें।",
        "te-IN": "Sarvam క్రెడిట్‌లు అయిపోయాయి, కాబట్టి నేను ఇప్పుడు సమాధానం ఇవ్వలేను. దయచేసి తర్వాత మళ్లీ ప్రయత్నించండి.",
        "ta-IN": "Sarvam கிரெடிட்கள் தீர்ந்துவிட்டன, எனவே இப்போது பதிலளிக்க முடியாது. பிறகு மீண்டும் முயற்சிக்கவும்.",
    },
    "bad_key": {
        "en-IN": "I cannot reach Sarvam because the API key was rejected. Check the Sarvam key, then try again.",
        "hi-IN": "Sarvam API कुंजी अस्वीकार हो गई, इसलिए मैं जुड़ नहीं सकता। कुंजी जाँचें, फिर कोशिश करें।",
        "te-IN": "Sarvam API కీ తిరస్కరించబడింది, కాబట్టి నేను కనెక్ట్ కాలేను. కీని తనిఖీ చేసి మళ్లీ ప్రయత్నించండి.",
        "ta-IN": "Sarvam API விசை நிராகரிக்கப்பட்டதால் இணைக்க முடியவில்லை. விசையைச் சரிபார்த்து மீண்டும் முயற்சிக்கவும்.",
    },
    "rate_limited": {
        "en-IN": "Sarvam is busy right now. Please wait a moment and try again.",
        "hi-IN": "Sarvam अभी व्यस्त है। कृपया थोड़ी देर रुककर फिर कोशिश करें।",
        "te-IN": "Sarvam ఇప్పుడు బిజీగా ఉంది. కాసేపు ఆగి మళ్లీ ప్రయత్నించండి.",
        "ta-IN": "Sarvam இப்போது பிஸியாக உள்ளது. சிறிது நேரம் காத்திருந்து மீண்டும் முயற்சிக்கவும்.",
    },
    "timeout": {
        "en-IN": "That took too long, so I stopped. Please try again.",
        "hi-IN": "इसमें बहुत समय लग गया, इसलिए मैंने रोक दिया। कृपया फिर कोशिश करें।",
        "te-IN": "దీనికి చాలా సమయం పట్టింది, కాబట్టి నేను ఆపాను. దయచేసి మళ్లీ ప్రయత్నించండి.",
        "ta-IN": "இதற்கு அதிக நேரம் ஆனதால் நிறுத்தினேன். மீண்டும் முயற்சிக்கவும்.",
    },
    "google_reconnect": {
        "en-IN": "Your Google connection has expired. Reconnect Google, then ask me again.",
        "hi-IN": "आपका Google कनेक्शन समाप्त हो गया है। Google फिर से जोड़ें, फिर मुझसे पूछें।",
        "te-IN": "మీ Google కనెక్షన్ గడువు ముగిసింది. Googleని మళ్లీ కనెక్ట్ చేసి, మళ్లీ అడగండి.",
        "ta-IN": "உங்கள் Google இணைப்பு காலாவதியானது. Googleஐ மீண்டும் இணைத்து, மீண்டும் கேளுங்கள்.",
    },
    "computer": {
        "en-IN": "Your computer is not ready. Start it from the Computer panel, then ask me again.",
        "hi-IN": "आपका कंप्यूटर तैयार नहीं है। कंप्यूटर पैनल से उसे शुरू करें, फिर मुझसे पूछें।",
        "te-IN": "మీ కంప్యూటర్ సిద్ధంగా లేదు. కంప్యూటర్ ప్యానెల్ నుంచి దాన్ని ప్రారంభించి, మళ్లీ అడగండి.",
        "ta-IN": "உங்கள் கணினி தயாராக இல்லை. கணினி பலகத்திலிருந்து தொடங்கி, மீண்டும் கேளுங்கள்.",
    },
    "model": {
        "en-IN": "The AI service had a problem. Please try again in a moment.",
        "hi-IN": "AI सेवा में समस्या आई। कृपया थोड़ी देर में फिर कोशिश करें।",
        "te-IN": "AI సేవలో సమస్య వచ్చింది. కాసేపటి తర్వాత మళ్లీ ప్రయత్నించండి.",
        "ta-IN": "AI சேவையில் சிக்கல் ஏற்பட்டது. சிறிது நேரம் கழித்து மீண்டும் முயற்சிக்கவும்.",
    },
    "internal": {
        "en-IN": "Sorry, something went wrong on my side. Please try again in a moment.",
        "hi-IN": "माफ़ कीजिए, मेरी तरफ़ से कुछ गड़बड़ हो गई। कृपया थोड़ी देर में फिर कोशिश करें।",
        "te-IN": "క్షమించండి, నా వైపు ఏదో పొరపాటు జరిగింది. కాసేపటి తర్వాత మళ్ళీ ప్రయత్నించండి.",
        "ta-IN": "மன்னிக்கவும், என் பக்கம் ஏதோ பிழை ஏற்பட்டது. சிறிது நேரம் கழித்து மீண்டும் முயற்சிக்கவும்.",
    },
    "stuck": {
        "en-IN": "This task stopped because it was stuck for too long. Please try again.",
        "hi-IN": "यह काम बहुत देर तक अटका रहा, इसलिए रुक गया। कृपया फिर कोशिश करें।",
        "te-IN": "ఈ పని చాలాసేపు ఆగిపోయింది, కాబట్టి ఆపబడింది. దయచేసి మళ్లీ ప్రయత్నించండి.",
        "ta-IN": "இந்தப் பணி நீண்ட நேரம் சிக்கியதால் நிறுத்தப்பட்டது. மீண்டும் முயற்சிக்கவும்.",
    },
}

RECOVERY: dict[ErrorKind, Recovery] = {
    "out_of_credits": "retry",
    "bad_key": "retry",
    "rate_limited": "retry",
    "timeout": "retry",
    "google_reconnect": "google",
    "computer": "computer",
    "model": "retry",
    "internal": "retry",
    "stuck": "retry",
}


def user_message(kind: ErrorKind, language: str) -> str:
    table = MESSAGES[kind]
    return table.get(language, table["en-IN"])


def recovery_for(kind: ErrorKind) -> Recovery:
    return RECOVERY[kind]


def classify(error: BaseException) -> ErrorKind:
    if isinstance(error, TimeoutError):
        return "timeout"
    if isinstance(error, OutOfCreditsError):
        return "out_of_credits"
    if isinstance(error, SarvamAuthError):
        return "bad_key"
    if isinstance(error, RateLimitedError):
        return "rate_limited"
    if isinstance(error, SarvamError):
        text = str(error).lower()
        if error.status_code in (503, 504) or "timed out" in text or "network error" in text:
            return "timeout"
        return "model"
    if isinstance(error, GoogleReconnectRequired):
        return "google_reconnect"
    if isinstance(error, GoogleTimeoutError):
        return "timeout"
    name = type(error).__name__
    if name == "ComputerError":
        return "computer"
    return "internal"


def describe(error: BaseException, language: str) -> tuple[ErrorKind, str, Recovery]:
    kind = classify(error)
    return kind, user_message(kind, language), recovery_for(kind)
