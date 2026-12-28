"""Single entry point for every Sarvam API call the app makes.

Facts about the API live in docs/SARVAM_API_NOTES.md; re-check the docs before
changing parameters here.
"""

import asyncio
import base64
import json
import logging
import random
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx
from sarvamai import AsyncSarvamAI
from sarvamai.core.api_error import ApiError

from app.config import SUPPORTED_LANGUAGES, Settings, get_settings

log = logging.getLogger(__name__)


EmbedKind = Literal["document", "query", "similarity"]
EMBED_PREFIX: dict[EmbedKind, str] = {
    "document": "title: none | text: ",
    "query": "task: search result | query: ",
    "similarity": "task: sentence similarity | query: ",
}

# Sentinel meaning "leave the parameter out of the request".
_OMIT: Any = ...
SARVAM_CALL_TIMEOUT = 60.0


class SarvamError(Exception):
    def __init__(self, message: str, status_code: int | None = None, body: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.body = body


class SarvamAuthError(SarvamError):
    pass


class OutOfCreditsError(SarvamError):
    pass


class RateLimitedError(SarvamError):
    pass


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    raw_arguments: str


@dataclass
class ChatResult:
    content: str | None
    tool_calls: list[ToolCall]
    finish_reason: str | None
    reasoning: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)

    def assistant_message(self) -> dict[str, Any]:
        """The message to append to history before sending tool results back."""
        msg: dict[str, Any] = {"role": "assistant", "content": self.content or ""}
        if self.tool_calls:
            msg["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.name, "arguments": tc.raw_arguments},
                }
                for tc in self.tool_calls
            ]
        return msg

    def json(self) -> Any:
        if not self.content:
            raise SarvamError("Expected JSON content but the model returned none")
        return json.loads(_strip_code_fence(self.content))


@dataclass
class Transcript:
    text: str
    language_code: str | None


def _strip_code_fence(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else ""
        if t.rstrip().endswith("```"):
            t = t.rstrip()[:-3]
    return t.strip()


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _map_error(status: int | None, body: Any) -> SarvamError:
    msg = f"Sarvam API error {status}: {str(body)[:300]}"
    if status in (401, 403):
        return SarvamAuthError(msg, status, body)
    if status == 402:
        return OutOfCreditsError(msg, status, body)
    if status == 429:
        return RateLimitedError(msg, status, body)
    return SarvamError(msg, status, body)


def _retryable(err: SarvamError) -> bool:
    return isinstance(err, RateLimitedError) or (err.status_code or 0) >= 500


async def _with_retries[T](fn: Callable[[], Awaitable[T]], attempts: int = 4) -> T:
    delay = 1.0
    for attempt in range(1, attempts + 1):
        try:
            return await asyncio.wait_for(fn(), SARVAM_CALL_TIMEOUT)
        except ApiError as e:
            err = _map_error(e.status_code, e.body)
        except httpx.HTTPStatusError as e:
            err = _map_error(e.response.status_code, e.response.text)
        except TimeoutError:
            err = SarvamError("Sarvam request timed out", 504)
        except (httpx.TimeoutException, httpx.TransportError) as e:
            err = SarvamError(f"Network error talking to Sarvam: {e}", None)
            err.status_code = 503
        if not _retryable(err) or attempt == attempts:
            raise err
        sleep_for = delay + random.uniform(0, 0.5)
        log.warning("Sarvam call failed (%s), retrying in %.1fs", err, sleep_for)
        await asyncio.sleep(sleep_for)
        delay *= 2
    raise AssertionError("unreachable")


def _parse_chat(resp: Any) -> ChatResult:
    choice = _get(resp, "choices")[0]
    message = _get(choice, "message")
    calls: list[ToolCall] = []
    for tc in _get(message, "tool_calls") or []:
        fn = _get(tc, "function")
        raw = _get(fn, "arguments") or "{}"
        try:
            args = json.loads(raw) if isinstance(raw, str) else dict(raw)
        except json.JSONDecodeError:
            args = {"_invalid_json": raw}
        calls.append(
            ToolCall(
                # Tool results are matched back by id, so never let it be empty.
                id=_get(tc, "id") or f"call_{uuid.uuid4().hex[:16]}",
                name=_get(fn, "name"),
                arguments=args,
                raw_arguments=raw if isinstance(raw, str) else json.dumps(raw),
            )
        )
    usage = _get(resp, "usage")
    usage_dict = usage.model_dump() if hasattr(usage, "model_dump") else (usage or {})
    return ChatResult(
        content=_get(message, "content"),
        tool_calls=calls,
        finish_reason=_get(choice, "finish_reason"),
        reasoning=_get(message, "reasoning_content"),
        usage=usage_dict,
    )


def json_schema_format(name: str, schema: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "json_schema",
        "json_schema": {"name": name, "schema": schema, "strict": True},
    }


class SarvamClient:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()
        self._sdk = AsyncSarvamAI(api_subscription_key=self.settings.sarvam_api_key)
        self._http = httpx.AsyncClient(
            base_url=self.settings.sarvam_base_url,
            headers={"api-subscription-key": self.settings.sarvam_api_key},
            timeout=httpx.Timeout(60.0, connect=10.0),
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def chat(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        tools: Sequence[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        response_format: dict[str, Any] | None = None,
        reasoning: bool = True,
        reasoning_effort: Literal["low", "medium", "high"] = "low",
        max_tokens: int = 4096,
        temperature: float | None = None,
        model: str | None = None,
    ) -> ChatResult:
        """Chat completion with optional tools / structured output.

        Reasoning on sarvam-105b is slow (often 1-2k tokens, 10s+ even for trivial
        prompts), so callers should pass reasoning=False unless planning quality matters.
        Reasoning tokens count against max_tokens, so a reply can come back empty with
        finish_reason "length"; we retry once with reasoning off.
        """

        async def call(reason: bool, tokens: int) -> ChatResult:
            async def do() -> Any:
                return await self._sdk.chat.completions_v2(
                    messages=list(messages),  # type: ignore[arg-type]
                    model=model or self.settings.sarvam_chat_model,
                    tools=list(tools) if tools else _OMIT,
                    tool_choice=tool_choice if tool_choice is not None else _OMIT,
                    response_format=response_format if response_format else _OMIT,  # type: ignore[arg-type]
                    # Docs say null disables reasoning, but the API only honours "none" (verified 2026-12-26).
                    reasoning_effort=reasoning_effort if reason else "none",
                    max_tokens=tokens,
                    temperature=temperature if temperature is not None else _OMIT,
                )

            result = _parse_chat(await _with_retries(do))
            log.info(
                "sarvam.chat model=%s reasoning=%s finish=%s usage=%s",
                model or self.settings.sarvam_chat_model,
                reason,
                result.finish_reason,
                result.usage,
            )
            return result

        result = await call(reasoning, max_tokens)
        if result.finish_reason == "length" and not result.content and not result.tool_calls:
            result = await call(False, max(max_tokens, 4096))
        return result

    async def chat_json(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        schema_name: str,
        schema: dict[str, Any],
        reasoning: bool = False,
        attempts: int = 3,
        **kwargs: Any,
    ) -> Any:
        """Structured output call. Strict json_schema is not always honoured
        (unescaped quotes in long strings happen), so invalid JSON is retried."""
        last: Exception | None = None
        for _ in range(attempts):
            result = await self.chat(
                messages,
                response_format=json_schema_format(schema_name, schema),
                reasoning=reasoning,
                **kwargs,
            )
            try:
                return result.json()
            except (json.JSONDecodeError, SarvamError) as e:
                last = e
                log.warning("Invalid JSON from model for %s: %s", schema_name, e)
        raise SarvamError(f"Model did not return valid JSON for {schema_name}: {last}")

    async def stt(
        self, audio: bytes, filename: str = "audio.webm", language_code: str = "unknown"
    ) -> Transcript:
        async def do() -> Any:
            return await self._sdk.speech_to_text.transcribe(
                file=(filename, audio),
                model=self.settings.sarvam_stt_model,  # type: ignore[arg-type]
                language_code=language_code,  # type: ignore[arg-type]
            )

        resp = await _with_retries(do)
        return Transcript(
            text=_get(resp, "transcript") or "",
            language_code=_get(resp, "language_code"),
        )

    async def tts(self, text: str, language_code: str, speaker: str | None = None) -> bytes:
        voice = speaker or self.settings.language_voices.get(language_code)
        if not voice:
            raise SarvamError(f"No TTS speaker configured for {language_code} (LANGUAGE_VOICES)")

        async def do() -> Any:
            return await self._sdk.text_to_speech.convert(
                text=text,
                language_code=language_code,  # type: ignore[arg-type]
                speaker=voice,  # type: ignore[arg-type]
                model=self.settings.sarvam_tts_model,  # type: ignore[arg-type]
            )

        resp = await _with_retries(do)
        audios = _get(resp, "audios") or []
        if not audios:
            raise SarvamError("TTS returned no audio")
        return b"".join(base64.b64decode(a) for a in audios)

    async def embed(self, texts: Sequence[str], kind: EmbedKind = "document") -> list[list[float]]:
        if not texts:
            return []
        prefix = EMBED_PREFIX[kind]
        payload = {
            "model": self.settings.sarvam_embed_model,
            "input": [prefix + t for t in texts],
        }

        async def do() -> Any:
            r = await self._http.post("/v2/embeddings", json=payload)
            r.raise_for_status()
            return r.json()

        data = await _with_retries(do)
        items = sorted(data["data"], key=lambda d: d["index"])
        return [item["embedding"] for item in items]

    async def identify_language(self, text: str) -> tuple[str | None, str | None]:
        async def do() -> Any:
            return await self._sdk.text.identify_language(input=text[:1000])

        resp = await _with_retries(do)
        return _get(resp, "language_code"), _get(resp, "script_code")


def normalize_language(code: str | None, fallback: str = "en-IN") -> str:
    return code if code in SUPPORTED_LANGUAGES else fallback


_client: SarvamClient | None = None


def get_sarvam() -> SarvamClient:
    global _client
    if _client is None:
        _client = SarvamClient()
    return _client
