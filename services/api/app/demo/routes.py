"""Pipeline preview: runs one request through every Sarvam model the product uses and
reports each step (model, latency, output). Nothing is executed on the user's accounts."""

import base64
import math
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

from app.auth.deps import current_user
from app.config import get_settings
from app.models import User
from app.sarvam import SarvamError, get_sarvam, normalize_language

router = APIRouter(prefix="/api/demo", tags=["demo"])

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"
MAX_AUDIO_BYTES = 5 * 1024 * 1024
LANGUAGE_NAMES = {"en-IN": "English", "hi-IN": "Hindi", "te-IN": "Telugu", "ta-IN": "Tamil"}

# Descriptions give the embedding something to match against; bare folder names are too short.
FOLDER_DESCRIPTIONS = {
    "Jobs": "job applications, resumes, interviews, recruiters, offers, careers",
    "Travel": "flights, trains, buses, hotels, trips, tickets, visas, itineraries",
    "Finance": "bills, bank, payments, salary, taxes, investments, insurance",
    "Shopping": "orders, deliveries, returns, products, online shopping",
    "Health": "doctor appointments, medicines, hospital, fitness, lab reports",
    "Work": "meetings, projects, colleagues and deadlines at the user's current job",
    "Personal": "family, friends, events, birthdays, hobbies",
}

PLANNER_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": name,
            "description": desc,
            "parameters": {"type": "object", "properties": props, "required": list(props)},
        },
    }
    for name, desc, props in [
        (
            "gmail_search",
            "Search the user's Gmail.",
            {"query": {"type": "string", "description": "Gmail search query"}},
        ),
        (
            "gmail_draft_reply",
            "Draft a reply to an email (sent only after approval).",
            {
                "about": {"type": "string", "description": "Which email to reply to"},
                "instructions": {"type": "string", "description": "What the reply should say"},
            },
        ),
        (
            "calendar_create_event",
            "Create a Google Calendar event (after approval).",
            {
                "title": {"type": "string"},
                "start": {"type": "string", "description": "Start date/time in natural language"},
                "duration_minutes": {"type": "integer"},
            },
        ),
        (
            "browser_task",
            "Do a task on the web with the user's cloud computer (search, compare, fill forms).",
            {"goal": {"type": "string", "description": "Goal for the browser agent, in English"}},
        ),
        (
            "ask_user",
            "Ask the user a clarifying question when the request cannot be started.",
            {"question": {"type": "string"}},
        ),
    ]
]


class Step(BaseModel):
    key: str
    label: str
    model: str
    ms: int
    output: dict[str, Any]


class DemoOut(BaseModel):
    language: str
    steps: list[Step]
    reply_text: str
    audio_b64: str | None


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)) or 1.0)


@router.post("/run", response_model=DemoOut)
async def run_demo(
    text: str | None = Form(default=None),
    audio: UploadFile | None = File(default=None),
    user: User = Depends(current_user),
) -> DemoOut:
    s = get_settings()
    sarvam = get_sarvam()
    steps: list[Step] = []

    def add(key: str, label: str, model: str, started: float, output: dict[str, Any]) -> None:
        steps.append(
            Step(
                key=key,
                label=label,
                model=model,
                ms=int((time.perf_counter() - started) * 1000),
                output=output,
            )
        )

    try:
        if audio is not None:
            data = await audio.read()
            if not data or len(data) > MAX_AUDIO_BYTES:
                raise HTTPException(400, "Voice note is empty or too large")
            t = time.perf_counter()
            transcript = await sarvam.stt(data, filename=audio.filename or "voice.webm")
            request = transcript.text.strip()
            language = normalize_language(transcript.language_code, user.default_language)
            add(
                "stt",
                "Speech to text",
                s.sarvam_stt_model,
                t,
                {"transcript": request, "detected_language": transcript.language_code},
            )
        else:
            request = (text or "").strip()
            if not request:
                raise HTTPException(400, "Type a request or record a voice note")
            t = time.perf_counter()
            code, script = await sarvam.identify_language(request)
            language = normalize_language(code, user.default_language)
            add("lid", "Language detection", "sarvam text-lid", t, {"language": code, "script": script})
        if not request:
            raise HTTPException(422, "Could not hear anything in the voice note")

        t = time.perf_counter()
        names = list(FOLDER_DESCRIPTIONS)
        vectors = await sarvam.embed([f"{n}: {FOLDER_DESCRIPTIONS[n]}" for n in names], kind="document")
        [query_vec] = await sarvam.embed([request], kind="query")
        scores = sorted(
            ((round(_cosine(query_vec, v), 3), n) for v, n in zip(vectors, names, strict=True)), reverse=True
        )
        add(
            "embed",
            "Memory folder routing",
            s.sarvam_embed_model,
            t,
            {"folder": scores[0][1], "top_scores": {n: sc for sc, n in scores[:3]}},
        )

        t = time.perf_counter()
        plan = await sarvam.chat(
            [
                {"role": "system", "content": (PROMPTS / "demo_planner.md").read_text()},
                {"role": "user", "content": request},
            ],
            tools=PLANNER_TOOLS,
            tool_choice="required",
            reasoning=True,
            reasoning_effort="low",
        )
        call = plan.tool_calls[0] if plan.tool_calls else None
        planned = (
            {"tool": call.name, "arguments": call.arguments} if call else {"tool": None, "text": plan.content}
        )
        add("plan", "Plan the task (tool calling)", s.sarvam_chat_model, t, planned)

        t = time.perf_counter()
        language_name = LANGUAGE_NAMES[language]
        reply = await sarvam.chat(
            [
                {
                    "role": "system",
                    "content": (PROMPTS / "demo_reply.md").read_text().format(language_name=language_name),
                },
                {"role": "user", "content": f"Request: {request}\nPlanned action: {planned}"},
            ],
            reasoning=False,
            max_tokens=400,
        )
        reply_text = (reply.content or "").strip()
        add("reply", f"Reply in {language_name}", s.sarvam_chat_model, t, {"text": reply_text})

        audio_b64 = None
        if reply_text:
            t = time.perf_counter()
            wav = await sarvam.tts(reply_text, language)
            audio_b64 = base64.b64encode(wav).decode()
            add(
                "tts",
                "Text to speech",
                s.sarvam_tts_model,
                t,
                {"voice": s.language_voices.get(language), "bytes": len(wav)},
            )
    except SarvamError as e:
        raise HTTPException(502, f"Sarvam call failed: {e}") from e

    return DemoOut(language=language, steps=steps, reply_text=reply_text, audio_b64=audio_b64)
