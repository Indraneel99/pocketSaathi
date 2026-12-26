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
- **Reasoning gotcha:** reasoning tokens count against `max_tokens` (default 2048). With a low `max_tokens` you can get `finish_reason: "length"` and empty `content`. Reasoning appears in `message.reasoning_content`.
- **Verified 2026-12-26 (docs are wrong here):** `reasoning_effort: null` does **not** disable reasoning on `sarvam-105b` (the SDK also drops `None`). Only the string **`"none"`** disables it. With reasoning on, even "say hi in 3 words" used ~1,800 reasoning tokens and 11 to 14 s; with `"none"` it returned in well under a second. `sarvam-105b-conversations` also has no reasoning. Our client sends `"none"` when `reasoning=False`.
- Streaming: `stream=True`; reasoning streams in `delta.reasoning_content` before `delta.content`.
- Pricing (through end of 2026, per docs): ₹10 / 1M input tokens, ₹25 / 1M output tokens.

**Usage in pocketSaathi**

| Call | Model | Reasoning | Output |
|---|---|---|---|
| Dispatcher | `sarvam-105b` | `low` (default) | tool calls / reply |
| Browser sub-agent step | `sarvam-105b` | off (`"none"`), switch to `low` if accuracy drops | `json_schema` action |
| Folder router, fact extractor, email triage | `sarvam-105b` | off (`"none"`) | `json_schema` |
| Briefing, localised summaries | `sarvam-105b` | off (`"none"`) | text |

### Day-1 validation results (2026-12-26, `scripts/smoke_sarvam.py`)

| Test | Reasoning off | Reasoning `low` |
|---|---|---|
| Tool selection, 12 prompts in en/hi/te/ta | 9/12 | 11/12 |
| Browser actions, 5 scripted steps (with `prompts/browser_agent.md`) | 5/5 | 5/5 |
| Latency per call | 0.2 to 1 s | 0.4 to 2 s |

- Most tool "misses" were the model asking a clarifying question in plain text instead of calling `ask_user`. The dispatcher should treat a plain-text reply as a valid turn end.
- Without the explicit "one action, check the id matches its label" rules, the browser agent planned several steps in `thought` and picked a wrong element (2/5). The rules plus one worked example fixed it.
- Strict `json_schema` is not always honoured: occasional invalid JSON (unescaped quotes in long text). `SarvamClient.chat_json` retries up to 3 times.
- Tool arguments sometimes keep native-script search terms (e.g. Gmail query `बिजली बिल`). Acceptable for Gmail search, but the dispatcher prompt should ask for English plus original terms.
- Hindi "add an appointment tomorrow 5pm" once called `calendar_list_events` (checking for conflicts first). Acceptable.

### TTS voices (validated)

| Language | Speaker (`bulbul:v4-flash`) | TTS latency | STT round trip detected |
|---|---|---|---|
| en-IN | `simran_en_conversation` | 0.8 s | en-IN |
| hi-IN | `simran_hi_assistant` | 0.7 s | hi-IN |
| te-IN | `pooja_te_conversation` | 0.7 s | te-IN |
| ta-IN | `vijay_ta_narration` (only male Tamil v4 voices in SDK list) | 0.8 s | ta-IN |

The full v4-flash speaker list is the `speaker` Literal in the `sarvamai` SDK (`text_to_speech.convert`). The SDK has no embeddings method; we call `/v2/embeddings` with httpx.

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
