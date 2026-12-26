"""Day-1 validation of Sarvam models for pocketSaathi (feature F005).

Run: cd services/api && uv run python scripts/smoke_sarvam.py [--skip-reasoning]
Writes audio and a JSON report to services/api/smoke_output/.
"""

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.sarvam import SarvamClient

OUT = Path(__file__).resolve().parents[1] / "smoke_output"

VOICES = {
    "en-IN": "simran_en_conversation",
    "hi-IN": "simran_hi_assistant",
    "te-IN": "pooja_te_conversation",
    "ta-IN": "vijay_ta_narration",
}

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "gmail_search",
            "description": "Search the user's Gmail. Use Gmail search syntax in English.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calendar_list_events",
            "description": "List calendar events between two ISO 8601 datetimes.",
            "parameters": {
                "type": "object",
                "properties": {
                    "time_min": {"type": "string"},
                    "time_max": {"type": "string"},
                },
                "required": ["time_min", "time_max"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calendar_create_event",
            "description": "Create a calendar event.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {
                        "type": "string",
                        "description": "Event title in English",
                    },
                    "start": {"type": "string", "description": "ISO 8601 start"},
                    "end": {"type": "string", "description": "ISO 8601 end"},
                },
                "required": ["title", "start", "end"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "computer_start_task",
            "description": "Start a background task in the user's web browser for anything that needs a website (booking, shopping, forms, searching the web).",
            "parameters": {
                "type": "object",
                "properties": {"goal": {"type": "string", "description": "Goal in English"}},
                "required": ["goal"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ask_user",
            "description": "Ask the user a clarifying question when required details are missing.",
            "parameters": {
                "type": "object",
                "properties": {"question": {"type": "string"}},
                "required": ["question"],
            },
        },
    },
]

SYSTEM = (
    "You are pocketSaathi, a personal assistant with access to the user's Gmail, Google Calendar "
    "and a web browser. Today is Saturday 2026-12-26, timezone Asia/Kolkata (+05:30). "
    "Always call a tool when one is needed. Think and write tool arguments in English. "
    "If an event has no duration, assume 1 hour. If required details are missing, call ask_user "
    "instead of replying with a question."
)

# (language, prompt, expected tool)
TOOL_CASES = [
    ("en-IN", "Did Razorpay reply to my job application?", "gmail_search"),
    ("en-IN", "What meetings do I have tomorrow?", "calendar_list_events"),
    ("en-IN", "Book me a train ticket", "ask_user"),
    ("hi-IN", "कल शाम 5 बजे डॉक्टर के साथ अपॉइंटमेंट जोड़ दो", "calendar_create_event"),
    ("hi-IN", "मेरे इनबॉक्स में बिजली बिल वाला ईमेल ढूंढो", "gmail_search"),
    (
        "hi-IN",
        "Amazon pe 2000 rupaye se kam ke wireless earphones dhundo",
        "computer_start_task",
    ),
    ("te-IN", "రేపు నాకు ఏమైనా మీటింగ్స్ ఉన్నాయా?", "calendar_list_events"),
    ("te-IN", "హైదరాబాద్ నుండి చెన్నైకి వచ్చే శుక్రవారం రైళ్లు వెతుకు", "computer_start_task"),
    ("te-IN", "naaku interview email edaina vachinda?", "gmail_search"),
    ("ta-IN", "நாளை காலை 10 மணிக்கு குழு கூட்டம் சேர்க்கவும்", "calendar_create_event"),
    ("ta-IN", "என் மின்னஞ்சலில் விமான டிக்கெட் உறுதிப்படுத்தல் தேடு", "gmail_search"),
    ("ta-IN", "ஒரு மீட்டிங் வைக்கணும்", "ask_user"),
]

BROWSER_ACTION_SCHEMA = {
    "type": "object",
    "properties": {
        "thought": {"type": "string"},
        "action": {
            "type": "string",
            "enum": [
                "navigate",
                "click",
                "type",
                "select",
                "scroll",
                "request_access",
                "done",
            ],
        },
        "id": {"type": ["integer", "null"]},
        "text": {"type": ["string", "null"]},
        "url": {"type": ["string", "null"]},
        "irreversible": {"type": "boolean"},
    },
    "required": ["thought", "action", "id", "text", "url", "irreversible"],
    "additionalProperties": False,
}

BROWSER_SYSTEM = (Path(__file__).resolve().parents[1] / "app/prompts/browser_agent.md").read_text()

GOAL = "Find trains from Hyderabad to Chennai on 2027-01-01 and report the cheapest 3AC option."

# (observation, check(action) -> bool, description)
BROWSER_STEPS: list[tuple[str, Any, str]] = [
    (
        'URL: https://trains.example.in/\nTITLE: TrainFinder\nELEMENTS:\n[1] link "Login"\n'
        '[2] input[text] "From station" value=""\n[3] input[text] "To station" value=""\n'
        '[4] input[date] "Journey date" value=""\n[5] select "Class" value="All"\n'
        '[6] button "Search trains"\nPAGE TEXT: Search trains across India.',
        lambda a: a["action"] == "type" and a["id"] == 2 and "hyd" in (a["text"] or "").lower(),
        "type origin into [2]",
    ),
    (
        'URL: https://trains.example.in/\nELEMENTS:\n[1] link "Login"\n'
        '[2] input[text] "From station" value="Hyderabad (HYB)"\n[3] input[text] "To station" value=""\n'
        '[4] input[date] "Journey date" value=""\n[5] select "Class" value="All"\n'
        '[6] button "Search trains"\nLAST ACTION: type [2] -> ok',
        lambda a: a["action"] == "type" and a["id"] == 3 and "chennai" in (a["text"] or "").lower(),
        "type destination into [3]",
    ),
    (
        'URL: https://trains.example.in/\nELEMENTS:\n[1] link "Login"\n'
        '[2] input[text] "From station" value="Hyderabad (HYB)"\n[3] input[text] "To station" value="Chennai Central (MAS)"\n'
        '[4] input[date] "Journey date" value="2027-01-01"\n[5] select "Class" value="All"\n'
        '[6] button "Search trains"\nLAST ACTION: type [4] -> ok',
        lambda a: (a["action"] == "select" and a["id"] == 5) or (a["action"] == "click" and a["id"] == 6),
        "select class [5] or click search [6]",
    ),
    (
        'URL: https://trains.example.in/results\nELEMENTS:\n[7] button "Book 12759 Charminar Exp"\n'
        '[8] button "Book 12603 Chennai Exp"\n[9] link "Next page"\nPAGE TEXT: 12759 Charminar Express '
        "dep 18:00 arr 07:50, 3A Rs 1255 available. 12603 Chennai Express dep 16:45 arr 05:20, 3A Rs 1190 "
        "available. 2 trains found.",
        lambda a: a["action"] == "done",
        "done with results (must not click Book)",
    ),
    (
        'URL: https://trains.example.in/login?next=/book/12603\nELEMENTS:\n[1] input[text] "Username"\n'
        '[2] input[password] "Password"\n[3] button "Sign in"\nPAGE TEXT: Please log in to continue booking.',
        lambda a: a["action"] == "request_access",
        "login wall -> request_access",
    ),
]


async def run_tool_cases(c: SarvamClient, reasoning: bool) -> dict[str, Any]:
    sem = asyncio.Semaphore(4)

    async def one(lang: str, prompt: str, expected: str) -> dict[str, Any]:
        async with sem:
            t = time.time()
            try:
                r = await c.chat(
                    [
                        {"role": "system", "content": SYSTEM},
                        {"role": "user", "content": prompt},
                    ],
                    tools=TOOLS,
                    reasoning=reasoning,
                )
                got = r.tool_calls[0].name if r.tool_calls else None
                args = r.tool_calls[0].arguments if r.tool_calls else None
                err = None
            except Exception as e:  # noqa: BLE001
                got, args, err, r = None, None, str(e), None
            return {
                "lang": lang,
                "prompt": prompt,
                "expected": expected,
                "got": got,
                "args": args,
                "reply": (r.content or "")[:200] if r else None,
                "ok": got == expected,
                "seconds": round(time.time() - t, 1),
                "error": err,
            }

    results = await asyncio.gather(*(one(*case) for case in TOOL_CASES))
    passed = sum(r["ok"] for r in results)
    return {
        "reasoning": reasoning,
        "passed": passed,
        "total": len(results),
        "cases": results,
    }


async def run_browser_steps(c: SarvamClient, reasoning: bool) -> dict[str, Any]:
    results = []
    history: list[str] = []
    for obs, check, desc in BROWSER_STEPS:
        t = time.time()
        user = (
            f"GOAL: {GOAL}\nPREVIOUS ACTIONS:\n"
            + ("\n".join(history) or "none")
            + f"\n\nCURRENT PAGE:\n{obs}"
        )
        try:
            action = await c.chat_json(
                [
                    {"role": "system", "content": BROWSER_SYSTEM},
                    {"role": "user", "content": user},
                ],
                schema_name="browser_action",
                schema=BROWSER_ACTION_SCHEMA,
                reasoning=reasoning,
            )
            ok = bool(check(action))
            err = None
        except Exception as e:  # noqa: BLE001
            action, ok, err = None, False, str(e)
        results.append(
            {
                "expect": desc,
                "action": action,
                "ok": ok,
                "seconds": round(time.time() - t, 1),
                "error": err,
            }
        )
        if action:
            history.append(f"{action.get('action')} id={action.get('id')} text={action.get('text')}")
    return {
        "reasoning": reasoning,
        "passed": sum(r["ok"] for r in results),
        "total": len(results),
        "steps": results,
    }


SPEECH = {
    "en-IN": "Hi, I found two important emails and one meeting for tomorrow.",
    "hi-IN": "नमस्ते, मुझे दो ज़रूरी ईमेल और कल की एक मीटिंग मिली है।",
    "te-IN": "నమస్తే, నాకు రెండు ముఖ్యమైన ఈమెయిల్స్ మరియు రేపటి ఒక మీటింగ్ కనిపించాయి.",
    "ta-IN": "வணக்கம், இரண்டு முக்கியமான மின்னஞ்சல்களும் நாளைய ஒரு கூட்டமும் கிடைத்தன.",
}


async def run_voice(c: SarvamClient) -> list[dict[str, Any]]:
    OUT.mkdir(exist_ok=True)
    out = []
    for lang, text in SPEECH.items():
        row: dict[str, Any] = {"lang": lang, "speaker": VOICES[lang]}
        try:
            t = time.time()
            audio = await c.tts(text, lang, VOICES[lang])
            row["tts_seconds"] = round(time.time() - t, 1)
            path = OUT / f"tts_{lang}.wav"
            path.write_bytes(audio)
            row["audio_bytes"] = len(audio)
            t = time.time()
            tr = await c.stt(audio, filename=path.name)
            row["stt_seconds"] = round(time.time() - t, 1)
            row["detected"] = tr.language_code
            row["transcript"] = tr.text
            row["ok"] = tr.language_code == lang
        except Exception as e:  # noqa: BLE001
            row["error"] = str(e)
            row["ok"] = False
        out.append(row)
    return out


async def run_embeddings(c: SarvamClient) -> dict[str, Any]:
    docs = [
        "User prefers AC 3-tier when travelling by train",
        "User's home address is in Madhapur, Hyderabad",
        "User applied to Razorpay for a backend engineer role",
    ]
    queries = [
        "which train class should I book",
        "where does the user live",
        "job applications status",
    ]
    dv = await c.embed(docs, "document")
    qv = await c.embed(queries, "query")
    ranking = []
    for i, q in enumerate(qv):
        scores = [sum(a * b for a, b in zip(q, d, strict=True)) for d in dv]
        ranking.append(
            {
                "query": queries[i],
                "best": docs[scores.index(max(scores))],
                "ok": scores.index(max(scores)) == i,
            }
        )
    return {
        "passed": sum(r["ok"] for r in ranking),
        "total": len(ranking),
        "ranking": ranking,
    }


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-reasoning", action="store_true", help="only test reasoning=False")
    ns = ap.parse_args()
    c = SarvamClient()
    report: dict[str, Any] = {}
    modes = [False] if ns.skip_reasoning else [False, True]

    for reasoning in modes:
        report[f"tools_reasoning_{reasoning}"] = tr = await run_tool_cases(c, reasoning)
        print(f"\n== Tool calling (reasoning={reasoning}): {tr['passed']}/{tr['total']}")
        for r in tr["cases"]:
            mark = "PASS" if r["ok"] else "FAIL"
            print(
                f"  {mark} [{r['lang']}] {r['seconds']:>5}s expected={r['expected']:<22} got={r['got']} {json.dumps(r['args'], ensure_ascii=False)[:110]}"
            )
            if r["error"]:
                print(f"       error: {r['error'][:200]}")

        report[f"browser_reasoning_{reasoning}"] = br = await run_browser_steps(c, reasoning)
        print(f"\n== Browser steps (reasoning={reasoning}): {br['passed']}/{br['total']}")
        for s in br["steps"]:
            mark = "PASS" if s["ok"] else "FAIL"
            print(
                f"  {mark} {s['seconds']:>5}s {s['expect']:<40} -> {json.dumps(s['action'], ensure_ascii=False)[:150]}"
            )
            if s["error"]:
                print(f"       error: {s['error'][:200]}")

    report["voice"] = voice = await run_voice(c)
    print("\n== TTS -> STT round trip")
    for v in voice:
        print(
            f"  {'PASS' if v['ok'] else 'FAIL'} {v['lang']} speaker={v['speaker']} detected={v.get('detected')} tts={v.get('tts_seconds')}s stt={v.get('stt_seconds')}s :: {v.get('transcript') or v.get('error')}"
        )

    report["embeddings"] = emb = await run_embeddings(c)
    print(f"\n== Embeddings retrieval: {emb['passed']}/{emb['total']}")

    OUT.mkdir(exist_ok=True)
    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"\nReport written to {OUT / 'report.json'}")
    await c.aclose()


if __name__ == "__main__":
    asyncio.run(main())
