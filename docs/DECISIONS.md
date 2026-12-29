# Decision log

Short records of decisions that shape the codebase. Add new entries at the bottom with the next number. Do not delete entries; if a decision is reversed, add a new entry that supersedes it.

Format: **Context** (why it came up), **Decision**, **Consequences**.

---

## D001: Mini version of Instinct / Muse flow on Sarvam models
- **Context:** Hackathon requires Sarvam products and Indian-language support (2 to 10 languages). Target experience is Instinct / Meta Muse: connected Gmail + Calendar, a dedicated computer per user, any task, approvals before sensitive actions.
- **Decision:** Replicate the flow, not the accuracy. Use `sarvam-105b` for both the dispatcher and the browser sub-agent. Design for graceful failure (stop and ask) rather than maximum autonomy.
- **Consequences:** Every agent loop needs step limits, loop detection and an explicit "needs help / access" path.

## D002: Languages: English, Hindi, Telugu, Tamil
- **Context:** Rules allow 2 to 10 languages.
- **Decision:** Support `en-IN`, `hi-IN`, `te-IN`, `ta-IN` end to end (STT, replies, TTS, UI strings, approval cards).
- **Consequences:** All user-facing generated text must take a target language. Agent reasoning and stored memories are in English.

## D003: Web app instead of messaging channels
- **Context:** Instinct and Muse are chat-first via iMessage/WhatsApp. Hackathon needs a UI and we have 5 days.
- **Decision:** A messaging-style web app (Next.js) with voice notes, live computer view, approval cards and memory folders.
- **Consequences:** No WhatsApp/Telegram integration in scope.

## D004: Gmail and Calendar via official APIs, browser only for everything else
- **Context:** Browser automation is the least reliable part with a smaller model.
- **Decision:** Gmail and Calendar actions use Google APIs as tools. The browser sub-agent is used only for sites without an API.
- **Consequences:** Needs Google OAuth with restricted Gmail scope (`gmail.modify`); app stays in Testing mode for the hackathon (see `GOOGLE_SETUP.md`).

## D005: Text-based browser observation, no screenshots for the model
- **Context:** `sarvam-105b` is a text model; screenshot understanding is not available.
- **Decision:** Each step, inject a script that indexes visible interactive elements (`data-ps-id`) and send the model a numbered element list + truncated page text. Actions reference element ids.
- **Consequences:** Canvas-heavy or highly dynamic sites will work poorly; demo tasks must be chosen accordingly. Screenshots are still captured for the UI (approval previews, step log) but not sent to the model.

## D006: Own agent loop instead of browser-use or similar frameworks
- **Context:** Frameworks are tuned for frontier vision models and add abstraction we would need to fight.
- **Decision:** Write our own loop (~300 to 400 lines) with prompts tuned for `sarvam-105b` and structured outputs.
- **Consequences:** Full control over prompts, guards and the policy gate; more code to own.

## D007: Policy gate in code ("Sentinel-lite")
- **Context:** Instinct's early users reported an email sent without approval and a successful prompt injection via email. Muse solves this with a separate Sentinel that is the sole permission authority.
- **Decision:** Every tool has a risk class (`read`, `internal`, `external`). External tools and irreversible browser actions require an approval record or an active grant (`once` or `task` scope). The LLM never executes tools directly.
- **Consequences:** Approval UX must be fast and clear. Injection can at worst propose an action the user then sees and denies.

## D008: Per-user Docker container as "the computer"
- **Context:** Instinct and Muse give each user a persistent cloud computer.
- **Decision:** One container per user from `sandbox/computer` (Chromium headed on Xvfb, noVNC, CDP). Browser profile on a per-user Docker volume so logins persist. Backend controls it with Playwright `connect_over_cdp` and manages it with the Docker SDK. Ports bound to localhost and proxied by the API.
- **Consequences:** Runs on one host with Docker. Idle containers are stopped after `COMPUTER_IDLE_MINUTES` (see D042); the volume persists.

## D009: No credential vault; user logs in via take-over
- **Context:** Instinct has a Vault; building a secure one is out of scope.
- **Decision:** When a site needs login, the agent pauses with `request_access(login)`. The user takes over the live view, logs in, and resumes. Sessions persist in the browser profile.
- **Consequences:** We never see or store site passwords.

## D010: Memory folders with auto-routing
- **Context:** Instinct uses one continuous thread, which early users found noisy. User requirement: chats should be auto-assigned to topic folders.
- **Decision:** Every chat belongs to a folder chosen by an LLM router on the first message (default folders + up to 12 total). Memories (English facts) are stored per folder with `embeddinggemma-2` vectors in pgvector. Retrieval = profile facts + current folder + vector search across folders.
- **Consequences:** Router mistakes are fixable by the user (move chat). Memory UI must allow view/edit/forget.

## D011: Sarvam embeddings instead of an open-source embedding model
- **Context:** Initially planned `multilingual-e5`. Research found Sarvam offers an OpenAI-compatible Embeddings API with `embeddinggemma-2`.
- **Decision:** Use `embeddinggemma-2` (768-d) via `POST /v2/embeddings`, with required task prefixes.
- **Consequences:** All AI stays on Sarvam; `vector(768)` columns; no local model to host.

## D012: Background work in-process, state in Postgres
- **Context:** Tasks must survive restarts and pause for approvals for minutes or hours, but we want minimal infra.
- **Decision:** asyncio worker inside the API process, task state and steps persisted in Postgres, APScheduler for cron jobs. No Redis/Celery.
- **Consequences:** Single API process for the prototype. Scale-out would need a real queue later.

## D013: Voice notes via REST STT (30-second cap)
- **Context:** Realtime streaming STT is more complex; push-to-talk is enough for the demo.
- **Decision:** Push-to-talk voice notes up to 30 seconds, sent to `POST /speech-to-text` with `saaras:v4` and `language_code="unknown"`.
- **Consequences:** No live barge-in conversation. Could upgrade to the realtime WebSocket later.

## D015: Reasoning on for the dispatcher, off elsewhere
- **Context:** Day-1 smoke tests: reasoning `low` gave 11/12 correct tool choices vs 9/12 off; browser steps were 5/5 either way with the tuned prompt; reasoning can occasionally add 10 s+ of latency.
- **Decision:** Dispatcher uses `reasoning_effort="low"`. Browser sub-agent, router, extractor, triage and summaries use `"none"`. Revisit the browser agent if real-site accuracy drops.
- **Consequences:** `SarvamClient.chat(reasoning=...)` is the single switch; it sends `"none"` because `null` is ignored by the API.

## D016: Web proxies /api to the backend; one cookie for both
- **Context:** Avoid CORS and cookie headaches between Next.js (:3000) and FastAPI (:8000).
- **Decision:** Next.js `rewrites` forwards `/api/*` to the API. The OAuth callback goes directly to the API (registered redirect URI) and sets an HTTP-only `ps_session` cookie for `localhost`, which browsers share across ports. The noVNC iframe loads from the API origin so its websocket hits FastAPI directly (Next rewrites don't proxy websockets).
- **Consequences:** In production put web and API behind one domain (F042) so the same approach holds.

## D014: Stop before payment
- **Context:** Payments need Stripe Link-style one-time cards (as Instinct/Muse do), out of scope.
- **Decision:** The agent fills everything up to payment, then pauses with `request_access(payment)` so the user completes payment via take-over.
- **Consequences:** Ticket booking demos end at the payment page.

## D017: Native Homebrew Postgres 18 for local development
- **Context:** On the dev Mac, Docker image pulls were unreliable on day 1, and Homebrew's pgvector 1.0 bottle only ships for postgresql@18/@19.
- **Decision:** Run Postgres locally with `brew install postgresql@18 pgvector`. Keep the `pgvector/pgvector:pg16` compose service as a fallback; `make db` uses Homebrew if installed, otherwise Docker. The `pocketsaathi` role/db and `DATABASE_URL` are the same either way.
- **Consequences:** Docker is only needed for the per-user computers. The first migration runs `CREATE EXTENSION IF NOT EXISTS vector`, which needs superuser on a fresh DB (create it once as the Homebrew superuser).

## D018: Close Chromium gracefully before stopping a computer
- **Context:** Chromium writes cookies to disk lazily (about every 30 s) and on clean exit. `docker stop` killed it before it flushed, so logins were lost after an idle stop (verified 2026-12-26).
- **Decision:** `stop_computer` sends CDP `Browser.close` and waits briefly before `docker stop`.
- **Consequences:** Sessions the user or agent logged into survive idle reaping and restarts. If the CDP call fails it logs a warning and stops anyway.

## D019: Dispatcher state lives in the messages table; approvals pause and resume the turn
- **Context:** An external tool call can wait minutes for the user's approval, the API may restart in between, and the user can keep chatting meanwhile.
- **Decision:** The dispatcher keeps no in-memory conversation state. Every model call rebuilds history from `messages` (user, assistant with `tool_calls`, `tool` results). When the gate returns `pending_approval`, the turn stores an approval card (`role="card"`) and ends without a tool result. `POST /api/approvals/{id}` runs the tool with exactly the stored arguments, stores the outcome as the `tool` message for the original `tool_call_id`, and schedules a new turn in that chat. History building places each tool result straight after its call (even if user messages arrived in between) and inserts a "waiting for approval" placeholder for unresolved calls, so the sequence sent to Sarvam is always valid. One turn runs per chat at a time (`app/agent/turns.py`); a message arriving mid-turn causes one more turn afterwards.
- **Consequences:** Restarts lose at most a turn in flight, never an approval. Approved actions are executed by the approvals route, not by the model, so arguments cannot change between preview and execution.

## D020: "Allow for this task" in a plain chat is a 30-minute chat grant
- **Context:** The grant model was scoped to tasks, but most approvals come from dispatcher turns that have no task.
- **Decision:** `allow_task` on an approval without a task creates a grant with `scope_kind="chat"`, the chat id, the tool name and `expires_at = now + 30 min`. Task approvals still create `scope_kind="task"` grants (plus domain for browser actions). Added `grants.chat_id`, `grants.expires_at`, `approvals.tool_call_id`, `approvals.result`, `approvals.resolved_at` (migration `39537e2ab3d0`).
- **Consequences:** Repeated same-tool actions in one conversation (e.g. several invites) can be approved once, without a permanent "always allow".

## D021: Idle reaper treats an unreachable Docker daemon as "stopped"
- **Context:** On the dev Mac Docker Desktop often quits. The reaper then failed to stop the stale `ready` computer every minute and logged a full traceback each time (over 1 MB of logs overnight).
- **Decision:** On `DockerException` while stopping, mark the row `stopped` (ports cleared) with a one-line warning.
- **Consequences:** No log spam; the computer is started again on demand once Docker is back.

## D022: Recreate a user's computer when the image has been rebuilt
- **Context:** The provisioner reused containers by name, so fixes to `sandbox/computer` never reached existing users. Resolving the old (now untagged) image through the container also raised `NotFound` with Docker's containerd image store.
- **Decision:** On start, compare the container's image id string with the current `COMPUTER_IMAGE` id; if different, remove the container (waiting until it is gone) and create a new one on the same profile volume.
- **Consequences:** `make computer-image` followed by any start applies the new image. Logins survive because they live on the volume. A running computer keeps the old image until it is next started.

## D023: Task handlers are re-run from persisted steps; outcomes reach the chat as `event` messages
- **Context:** F014 needs tasks that survive restarts, pause for approvals or user replies, and end with a natural chat reply, without keeping state in memory.
- **Decision:** A task kind is an async handler `(TaskRun) -> result` (`app/worker/base.py`). Each run gets the task's persisted `steps` and `context`; after a restart, approval or reply the handler is simply called again and must continue from what is already recorded (browser handlers re-observe the page). `run.step()` commits the step before returning; `run.checkpoint()` (called inside `step()`) raises if the user cancelled, so cancel takes effect within one step. Pausing (`run.gate()` for a pending approval, `run.ask_user()`) stores a card message in the task's chat, sets `waiting_approval` / `waiting_user` and returns the task to the worker. `POST /api/approvals/{id}` executes the approved tool, then requeues the task; a denial also requeues it, and the handler decides how to continue (`run.resolved_approval()`). `POST /api/tasks/{id}/resume` stores `context.user_reply` and requeues. On startup the worker requeues every `running` task of a known kind. When a task finishes (done or failed, not cancelled) a `role="event"` message with the outcome JSON is added to the chat and a dispatcher turn is scheduled; the dispatcher sees it as a user-role turn starting with `EVENT_PREFIX` and replies in the user's language. Claiming uses `FOR UPDATE SKIP LOCKED`; kinds marked `exclusive_per_user` (browser tasks) run one at a time per user; `WORKER_MAX_CONCURRENT` (default 3) caps the total.
- **Consequences:** No step is lost or repeated across a crash, but handlers must be idempotent per step. Task results are passed to the model as data, so handlers must wrap any page or email text they put in `result` with `wrap_untrusted`.

## D024: Browser agent: irreversible steps are a gated tool, safety checks live in code
- **Context:** F018/F019/F021 need the browser sub-agent to act on real sites while the policy gate (AGENTS.md rule 1) and stop-and-ask rules (rule 4) hold even when the model ignores its prompt.
- **Decision:** The browser agent is the `browser` task kind (`exclusive_per_user`). Every step: observe, ask `sarvam-105b` for one action (strict json_schema, reasoning off; the retry after an invalid answer has reasoning on, and `BROWSER_REASONING=true` turns it on for every step), validate, then either execute it or, if it is irreversible, call `run.gate("browser_action", ...)`. `browser_action` is a registered `external` tool hidden from the dispatcher (`Tool.for_dispatcher=False`), so approvals, grants (task + domain) and the activity log are the same as for Gmail/Calendar. When the user approves, the approvals route runs it: it observes the page again and only acts if the URL and element label still match. Forced pauses (password field, OTP field, payment page) and the irreversible keyword list (en/hi/te/ta) are code, not prompt. Re-proposing an action the user denied is rejected by validation. Step screenshots are JPEGs under `MEDIA_DIR/screenshots/{task_id}/`, served by `GET /api/tasks/{id}/screenshots/{name}` (owner only, strict file-name pattern). `app.tools.computer` (the dispatcher's task tools) is imported by the dispatcher rather than `app.tools/__init__`, to avoid an import cycle through the worker and the policy gate. The dispatcher prompt gets a precomputed list of the next 7 dates, because the model got "next Friday" wrong across a year boundary.
- **Consequences:** A model that forgets `irreversible: true` still cannot submit a "Submit"/"Book"/"Pay" button without approval, but an irreversible button with an unusual label relies on the model's flag. Approved actions never run on a page that changed after the preview.

## D025: Observation heuristics for script-driven widgets
- **Context:** On real sites (IRCTC, erail.in) the model could not see calendar days or autocomplete suggestions (plain `div`/`td` with JS handlers), popups hid the page, the 150-element cap dropped the open calendar, and sites re-render forms after load.
- **Decision:** Besides native controls and ARIA roles, the observer lists elements with an `onclick` attribute or a pointer cursor (outermost only, short text, nothing interactive inside) as `clickable`, and direct children of containers named like autocomplete/suggest/typeahead/dropdown/listbox as `suggestion`; a script-clickable whose label repeats a native control's label is treated as its caption and dropped. Visible, uncovered elements win the 150 slots, covered ones are shown only as a count. `type` fills all but the last character and presses the last key, so keyup-driven autocompletes open (date/time/number inputs get a plain fill), and reports when a length limit truncated the text. If the tagged element disappears before an action runs (re-render), the action is retried once on the single element with the same kind and label on the same URL. New tasks close leftover tabs, which had starved the small computer's CPU (19 s page evaluations).
- **Consequences:** Works on the demo sites and in unit tests, at the cost of some noise (e.g. weekday headers listed as clickable). Sites with canvas UIs or unusual widgets still need take-over (D005).

## D026: Take-over is a flag on the computer, enforced by the browser agent in code
- **Context:** F020 needs the user to drive the live view (log in, solve a captcha, pay) while a task is paused, and "the agent never sends input while the user is in control" must hold even if a task is running or an approval is clicked meanwhile. noVNC's `view_only` is only a client-side setting.
- **Decision:** `computers.user_control_since` (migration `307cd794a16f`) is set by `POST /api/computer/takeover` and cleared by `POST /api/computer/release`, by resuming a computer task (`POST /api/tasks/{id}/resume` or the dispatcher's `computer_task_reply`, both via `runner.resume`, which clears it in the same transaction that requeues the task), and when the computer stops. The browser agent checks it (a fresh column read) at the start of a run, before every model step and again right before sending any input; if set, the task pauses as `waiting_user` with `question.kind = "takeover"` and a localized card. The gated `browser_action` tool refuses to run while it is set. `GET /api/computer` and the `computer.status` event report `user_control`, and the noVNC URL is interactive only then. An open live view touches the computer every minute so the idle reaper leaves it running. The computer's Chromium has a managed policy that turns off the password manager and card autofill, so nothing typed during a take-over is kept in the profile volume; text the model meant for a password/OTP field is stored as `(withheld)` in the step log.
- **Consequences:** An action already executing when the user presses Take over still finishes (under about a second); nothing new starts. Any resume of a browser task, including saying "continue" in the chat, hands control back. "Hand back" without a waiting task only releases the flag.

## D027: Tests use their own database
- **Context:** Tests commit real rows. With `make api` running, its worker claimed the tests' queued `browser` tasks and started real computer containers for throwaway test users (two leaked containers and volumes, flaky "task stuck" failures).
- **Decision:** `tests/conftest.py` points `DATABASE_URL` at `<dev db>_test` (or `TEST_DATABASE_URL`) before the app creates its engine and runs `alembic upgrade head` on it once per session. `make test-db` creates it with the vector extension; `make test` depends on it.
- **Consequences:** Tests and the dev server can run at the same time. A new migration is applied to the test database automatically on the next test run.

## D028: Folder routing runs at the start of the dispatcher turn
- **Context:** F009 requires POST /messages to return immediately. F022 needs the first message of a new chat classified into a folder before later memory retrieval (F024) uses that folder.
- **Decision:** `prepare_chat` runs at the start of `run_turn`, before the dispatcher loop. The first user message of a `kind=user` chat is classified with `sarvam-105b` (reasoning off). If the user already put the chat in a folder, that folder is kept and only a missing title is filled. Every 4th user message, a cheap topic-shift call may post a `folder_move` card; the chat is not moved unless the user PATCHes it. Briefings chats are never routed. A router failure files the chat in Personal rather than leaving it unfiled.
- **Consequences:** The HTTP POST stays fast. The first reply may wait ~1 s for routing. The sidebar (F026) learns about the filing from `chat.filed`.

## D029: Onboarding indexer starts after sign-in; greeting goes in Briefings
- **Context:** F025 must seed memory from Gmail and Calendar on first login without blocking the OAuth callback. The user's real inbox is also the development account, so live checks must not ingest unscoped personal mail.
- **Decision:** After a successful Google callback the API starts `run_onboarding` in the background (same pattern as computer provisioning). It reads the last ~200 messages as metadata + snippets (not full bodies), classifies them in batches of 10 with `sarvam-105b` json_schema, stores `users.gmail_history_id`, extracts facts, and posts the greeting as an assistant message in the Briefings chat. A second run is skipped once `gmail_history_id` is set, unless `force=True`. `POST /api/onboarding/start` retries. Live verification uses Gmail query `subject:"pocketSaathi test:"`.
- **Consequences:** Sign-in stays fast. The greeting language is `users.default_language` at the moment indexing finishes (the onboarding language picker is F035). F031 can poll from the stored historyId.

## D030: Assistant replies are spoken after the text is stored
- **Context:** F029 needs TTS for replies without delaying or dropping the text if Bulbul fails. REST TTS is capped at 2,500 characters.
- **Decision:** After a displayable assistant message is stored, `maybe_speak_reply` runs when `users.voice_replies` is on or the latest user message was a voice note. Text is markdown-stripped, split under 2,400 characters, synthesised with `bulbul:v4-flash` and the `LANGUAGE_VOICES` speaker, WAV chunks concatenated, saved under `MEDIA_DIR/tts`, and `message.audio_ready` is emitted. A TTS error is logged and the text reply stays.
- **Consequences:** The chat shows the text first; audio appears a moment later. Cards are not spoken. Tests stub TTS unless they are specifically testing F029.

## D031: Gmail watcher resets an expired history cursor instead of re-reading the inbox
- **Context:** F031 polls `history.list` from `users.gmail_history_id`. Gmail expires history after about a week, and a full inbox re-read would mix personal mail into development checks.
- **Decision:** The watcher only runs for users with a stored historyId and an active Google token. `history.list` `messageAdded` ids that are already in `email_index` are skipped. High-importance mail becomes a `suggestions` row with a localized summary; accepting it starts a dispatcher turn in that folder. If Gmail returns 404 for the historyId, the cursor is moved to the current mailbox historyId and no backfill is done.
- **Consequences:** A long downtime can miss mail that arrived while history was expired. Live checks insert labelled `pocketSaathi test:` mail and assert only on that suggestion.

## D032: Briefings are generated in code, then spoken
- **Context:** F032 needs a morning briefing with today's events, important unread mail, and pending work, in the user's language, with TTS. A full dispatcher turn could try tools or take actions.
- **Decision:** `generate_briefing` fetches calendar, unread Gmail metadata, and pending tasks/approvals/suggestions, wraps external text as untrusted, and asks `sarvam-105b` (reasoning off) for a short briefing. The assistant message is posted in the Briefings chat with `meta.type=briefing`. Briefing messages are always spoken, even if `voice_replies` is off. `POST /api/briefings` is "Brief me now". The scheduler checks every 15 minutes and posts at most one scheduled briefing per user per local day at `BRIEFING_HOUR`.
- **Consequences:** The scheduled job never sends mail or changes the calendar. Live checks scope unread mail to `subject:"pocketSaathi test:"`.

## D033: Onboarding greeting is rewritten after the language picker
- **Context:** F035 lets a new user pick a language after sign-in. D029 starts indexing immediately, so the greeting can be written in the default language before that choice.
- **Decision:** The onboarding screen saves language and voice first, then shows live setup progress (`GET /api/onboarding` plus `onboarding.progress` and `computer.status`). If a greeting already exists in another language, `PATCH /api/me` rewrites it with `relocalize_greeting`. When indexing finishes, the UI marks the user onboarded and opens `/app?welcome=1` on the Briefings chat.
- **Consequences:** Indexing still starts at sign-in, so setup can finish while the user is picking a language. The greeting the user sees matches the language they chose.

## D034: Editing a memory re-embeds it; forgetting deletes the superseded chain
- **Context:** F026 lets the user edit or forget a stored fact. Retrieval uses the stored embedding, and older facts stay in the table with `superseded_by` pointing at the replacement. A hard delete of only the active row would SET NULL that pointer and revive the old fact.
- **Decision:** `PATCH /api/memories/{id}` scrubs secrets, updates the text, and re-embeds with the document prefix. `DELETE /api/memories/{id}` hard-deletes the active fact and every older fact it superseded. Both publish `memory.updated`.
- **Consequences:** The next dispatcher or browser-agent turn sees the edited text, or no longer sees a forgotten fact. Secrets cannot be written back through the editor.

## D035: Calendar reminders and conflict warnings are produced in code
- **Context:** F033 needs a reminder before events, a suggestion when events overlap, and a conflict warning when the user is asked to create or move an event. Relying on the model to mention `preview.conflicts` is not reliable.
- **Decision:** APScheduler runs `check_user` every `CALENDAR_CHECK_MINUTES` (default 30), and once at startup. Events starting within 30 minutes post one Briefings reminder per event id. Overlapping busy pairs create one suggestion per pair. After the approval summary is generated, the policy gate appends a localized sentence listing conflict titles from the preview.
- **Consequences:** The warning is on the card even if the model omits it. Live checks create and delete labelled `pocketSaathi test:` events only.

## D036: Accepting a suggestion returns the new chat id
- **Context:** F037 renders suggestion cards. Accepting a suggestion already created a chat and started a dispatcher turn, but the POST response did not say which chat, so the UI could not open it.
- **Decision:** `POST /api/suggestions/{id}` with `accept` sets `chat_id` on the returned suggestion and publishes `chat.updated` for the new chat. The chat UI opens that chat and keeps the accepted card visible with its final state.
- **Consequences:** The sidebar refreshes from `chat.updated`. Listing suggestions still defaults to pending rows; the open chat keeps resolved cards in local state.

## D037: Demo seed is labelled and inserted, and the live browser demo uses scrape-friendly sites
- **Context:** F040 needs repeatable demo mail, calendar events and memories. The signed-in Google account on the development machine is a personal inbox, IRCTC/erail date pickers failed in F018, and sending mail to fictional addresses would leave the account.
- **Decision:** `scripts/seed_demo.py` inserts inbox messages and calendar events whose subjects/titles start with `pocketSaathi demo:`, seeds Profile/Jobs/Travel memories with `source_ref=seed_demo`, uses example.com From addresses so the Gmail watcher does not skip them as SENT, and sets Reply-To to the user's own address so a demo reply stays in that mailbox. Nothing is sent to a third party. The live computer demo uses books.toscrape.com and httpbin.org/forms/post; train booking is shown from the seeded confirmation email, with take-over as the fallback if a train site is attempted. `scripts/demo_run.py` keeps Gmail prompts scoped to the demo prefix.
- **Consequences:** A personal inbox can be rehearsed and cleaned without reading other mail. Judging on a dedicated demo account uses the same seed. The architecture train-search scenario is documented as a stretch with take-over, not as the required live path. The dispatcher must put "submit" in the browser goal when the user asked to submit; the policy gate, not the dispatcher, pauses before the click.

## D038: Failures are mapped to localized messages in code
- **Context:** F041 requires that Sarvam, Google and computer failures never show raw API or Docker text, and that stuck work does not hang silently.
- **Decision:** `app.errors` classifies exceptions and returns a localized message plus a recovery path (`retry`, `google`, `computer`). Turn failures, voice STT errors, computer start errors and Google reconnects use that mapping. Sarvam SDK calls time out at 60s, Google calls at 30s, and computer start at 90s. A scheduler watchdog marks `running` tasks failed if `updated_at` is older than `TASK_STUCK_MINUTES` (default 8) and leaves `waiting_user` / `waiting_approval` alone. The web app has `error.tsx` and `global-error.tsx`, a Google reconnect link, and recovery buttons on error chat messages.
- **Consequences:** The model still sees a short tool error, but the user sees a recovery action. Watchdog failures notify the chat like any other task outcome. Live checks simulate a bad Sarvam key, a stopped computer and an expired Google token without rotating the real credentials.

## D039: Production puts web and API on one HTTPS origin; the API reaches computers through the Docker host
- **Context:** F042 runs db, api, web and Caddy on one VM. Local development binds computer CDP/noVNC ports to `127.0.0.1` and the API process runs on the host. Inside the API container, `127.0.0.1` is the container itself, and ports bound only to host localhost are not reachable through `host.docker.internal`.
- **Decision:** Caddy terminates HTTPS and routes `/api/*` (including WebSockets) to the API and everything else to Next.js, so the session cookie, `/api/ws` and the noVNC iframe share one origin (D016). Compose sets `PUBLIC_ORIGIN` as `WEB_ORIGIN`, `API_BASE_URL` and the Google redirect URI. The API container mounts the Docker socket, sets `COMPUTER_HOST=host.docker.internal` and `COMPUTER_PUBLISH_HOST=0.0.0.0`, and rewrites Chromium's advertised CDP WebSocket URL to that host and published port. The API resolves `COMPUTER_HOST` to an IP before calling CDP, because Chromium rejects DevTools requests whose Host header is a DNS name other than localhost. The VM firewall exposes only 22, 80 and 443.
- **Consequences:** Local `make api` keeps the default localhost bind. A production deploy needs a DNS name, Google OAuth origins for that host, and a firewall that does not publish computer ports.

## D040: Judging host uses sslip.io until a dedicated domain exists
- **Context:** F042 needs a public HTTPS name. The pocketSaathi GCP project (`pocketsaathi-518914`) has no Cloud DNS zone or registered domain.
- **Decision:** Point `https://35-187-241-106.sslip.io` at the static IP of VM `pocketsaathi`. sslip.io resolves names of the form `<dashed-ip>.sslip.io` to that IP, so Caddy can obtain a Let's Encrypt certificate without buying a domain.
- **Consequences:** The public URL is tied to the reserved IP. If a real domain is added later, update DNS, `PUBLIC_ORIGIN`, `CADDY_SITE_ADDRESS`, and the Google OAuth origin/callback.

## D041: Start the computer only when it is needed, and stop it when the task is done
- **Context:** Sign-in started the per-user container immediately, and an open live view refreshed `last_active_at` every minute, so the 30-minute idle stop never ran while the app was open. On a shared VM each container holds 1 CPU and 2 GB for that whole time. The browser profile already lives on a Docker volume and survives a stop (D018).
- **Decision:** Do not start the container at sign-in or during onboarding. `ensure_computer` still runs when a browser task starts, and when the user clicks Start computer or Take over. When a computer task reaches done, failed or cancelled, stop the container if the user is not in control and no other computer task is queued, running or waiting. Handing control back with no task left also stops it. The idle reaper still stops a ready computer after `COMPUTER_IDLE_MINUTES` with no queued or running task, including one that has been waiting on the user, unless the user is currently in control. `stop_computer` publishes `computer.status` so the panel shows Off.
- **Consequences:** The next task pays a short cold start and comes back on the same profile, including cookies. A login or approval pause keeps the computer until the task ends or the idle window passes. Watching the panel no longer keeps the container alive by itself.

## D042: Keep the computer for a short session after a task, and pause on login walls
- **Context:** D041 stopped the container as soon as a browser task finished. A Wellfound login then broke across chat turns: the first task entered the email and marked itself done, the computer shut down, and "use Google login" started a new task that had to boot Chromium and reopen the page.
- **Decision:** Sign-in still does not start the computer. A finished or failed computer task leaves the container running and refreshes `last_active_at`. The idle reaper stops it after `COMPUTER_IDLE_MINUTES` (default 5) when no computer task is queued, running, or waiting and the user is not in control. Cancelling a computer task still stops the container immediately if nothing else needs it. Handing control back starts the idle clock and leaves the computer up. If the browser agent tries to finish or fail on a login, OTP, or payment wall, the task pauses as `waiting_user` instead of ending, so the next reply continues on the same page.
- **Consequences:** A follow-up in the same conversation can use the page that is already open. An abandoned session still releases the VM after a few minutes. D041's on-demand start stays; its immediate stop after every finished task is superseded.
