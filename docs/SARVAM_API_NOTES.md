# Sarvam API notes

Facts verified against the official docs on **2026-12-25**. Docs change; when in doubt, re-check the linked page (append `.md` to any docs URL for Markdown) or use the `sarvam-docs` MCP server. If docs and API disagree, trust the API response and note it here.

- Agent instructions from Sarvam: https://docs.sarvam.ai/api/developer-tools/build-with-ai.md
- Docs index: https://docs.sarvam.ai/llms.txt
- Live model list (no key needed): `GET https://api.sarvam.ai/v2/models`

## General

| Item | Value |
|---|---|
| Base URL | `https://api.sarvam.ai` |
| Auth | `api-subscription-key: $SARVAM_API_KEY` header (chat/speech/text APIs also accept `Authorization: Bearer`) |
| SDK | `sarvamai` on PyPI/npm. Check latest version with `pip index versions sarvamai`; do not pin from memory |
| Errors | `403` bad/missing key, `402` out of credits (retrying won't help), `429` rate limited (back off and retry) |
| Deprecated (do not use) | `sarvam-m`, `sarvam-30b`, `saarika:v2.5`, `saaras:v3` |

## LLM: `sarvam-105b`

Docs: https://docs.sarvam.ai/api/token-factory/models/sarvam-105b.md · https://docs.sarvam.ai/api/token-factory/chat-completions.md

- Endpoint: `POST /v2/chat/completions` (OpenAI-compatible). Python SDK: `client.chat.completions_v2(...)`. The OpenAI SDK with `base_url="https://api.sarvam.ai/v2"` also works.
- Model IDs: `sarvam-105b` (128K context, reasoning hybrid, on by default at `low`) and `sarvam-105b-conversations` (32K, no reasoning, tuned for real-time dialogue).
- Languages: 10 Indian languages + English; native script, romanised and code-mixed input.
- **Tool calling:** `tools` (functions only), `tool_choice` = `auto` | `none` | `required` | named function. Response has `finish_reason: "tool_calls"` and `message.tool_calls[]` with stringified JSON `arguments`. Append the assistant message and `{"role": "tool", "tool_call_id": ..., "content": ...}` then call again. `parallel_tool_calls: false` limits to one call per turn.
- **Structured outputs:** `response_format={"type": "json_schema", "json_schema": {"name": ..., "schema": {...}, "strict": true}}`. Result is a JSON string in `message.content`. `{"type": "json_object"}` also supported.
- **Reasoning gotcha:** reasoning tokens count against `max_tokens` (default 2048). With a low `max_tokens` you can get `finish_reason: "length"` and empty `content`. For short classify/extract calls pass `reasoning_effort=None` (Python) / `null` (JSON), or keep `max_tokens` generous. Reasoning appears in `message.reasoning_content`.
- Streaming: `stream=True`; reasoning streams in `delta.reasoning_content` before `delta.content`.
- Pricing (through end of 2026, per docs): ₹10 / 1M input tokens, ₹25 / 1M output tokens.

**Usage in pocketSaathi**

| Call | Model | Reasoning | Output |
|---|---|---|---|
| Dispatcher | `sarvam-105b` | `low` (default) | tool calls / reply |
| Browser sub-agent step | `sarvam-105b` | `low` | `json_schema` action |
| Folder router, fact extractor, email triage | `sarvam-105b` | off (`None`) | `json_schema` |
| Briefing, localised summaries | `sarvam-105b` | off | text |

## Speech-to-text: `saaras:v4`

Docs: https://docs.sarvam.ai/api/api-guides-tutorials/speech-to-text/which-api-to-use.md · https://docs.sarvam.ai/api/getting-started/supported-languages.md

- REST: `POST /speech-to-text`, synchronous, **max 30 seconds** of audio, all common formats (auto-detected).
- Auto language detection: `language_code="unknown"` on REST (the realtime WebSocket uses `auto` instead).
- Modes: `transcribe` (default), `translate` (English output), `verbatim`, `translit`, `codemix`.
- Realtime WebSocket (`/speech-to-text-realtime/ws`) exists with partial transcripts; not used in the prototype (D013).
- Our language codes: `en-IN`, `hi-IN`, `te-IN`, `ta-IN`.

## Text-to-speech: `bulbul:v4-flash`

Docs: https://docs.sarvam.ai/api/api-guides-tutorials/text-to-speech/overview.md · voices: https://docs.sarvam.ai/api/api-guides-tutorials/text-to-speech/voices.md

- REST: `POST /text-to-speech`. Always set `model` (default falls back to `bulbul:v3`), `language_code`, `speaker`.
- Response: base64 audio in `audios`.
- 200+ persona voices on v4-flash. Example from docs: `speaker="shubh_hi_ecomm"` for `hi-IN`. **Pick one speaker per language from the voices page** and put them in `LANGUAGE_VOICES` config; do not guess IDs.
- HTTP streaming and WebSocket variants exist if latency matters.

## Embeddings: `embeddinggemma-2`

Docs: https://docs.sarvam.ai/api/token-factory/embeddings-api.md

- `POST /v2/embeddings`, OpenAI-compatible (`client.embeddings.create(model="embeddinggemma-2", input=[...])` with OpenAI SDK + Sarvam base URL).
- 768-dimensional, unit-length vectors (dot product = cosine). `dimensions` param not supported (returns 400).
- Max 8,192 tokens per string; one oversize string fails the whole request.
- **Required prefixes** (results degrade without them):
  - Stored documents/memories: `title: none | text: <text>`
  - Search queries: `task: search result | query: <text>`
  - Duplicate detection: `task: sentence similarity | query: <text>`
- Price: ₹2 / 1M input tokens.

## Text APIs (translation, language ID)

Docs: https://docs.sarvam.ai/api/api-guides-tutorials/text-processing/overview.md

- Translate: `POST /translate` (Mayura / Sarvam Translate). Fallback only; the LLM handles translation inline.
- Identify language: `POST https://api.sarvam.ai/text-lid` with `{"input": "<text>"}` (max 1000 characters). Response has `language_code` (e.g. `hi-IN`, `te-IN`, `ta-IN`, `en-IN`) and `script_code` (`Latn` = romanised, `Deva`, `Telu`, `Taml`, ...). Docs: https://docs.sarvam.ai/api-reference/text/identify-language.md

## Other Sarvam options noted (not in scope)

- **Decisions API**: yes/no and choice classification with probabilities; could replace the LLM router for folder classification if it proves cheaper/faster.
- **Sarvam Voice Agents (Samvaad)** and **Managed Agents**: hosted platforms; we build our own orchestration instead.
- **Realtime STT** and **TTS streaming**: upgrade path for live voice conversation.
