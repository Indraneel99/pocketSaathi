# pocketSaathi Architecture

This is the design for the hackathon prototype. Decisions behind it are logged in `DECISIONS.md`; scope and status are tracked in `../featurelist.json`.

## 1. Goals and non-goals

**Goals**
- The same *flow* as Instinct / Meta Muse: sign in, connect Gmail and Calendar, get a dedicated computer, ask for anything, the agent does it and asks before sensitive actions, proactive help.
- Works in **English, Hindi, Telugu, Tamil** (text and voice).
- Uses Sarvam models for everything AI: LLM, speech-to-text, text-to-speech, embeddings.
- A memory layer that auto-files chats into **memory folders**.
- A polished web UI, demoable in 5 days.

**Non-goals (for the prototype)**
- Accuracy on par with Instinct/Muse (we use a cheaper model; we design to fail gracefully instead).
- Messaging-app channels (WhatsApp/iMessage), phone calls, mobile apps.
- Payments. The agent stops before payment and hands over to the user.
- A credential vault. Users log in to sites themselves via the live view; sessions persist in the browser profile.
- Multi-region scale. A few concurrent users on one machine is enough.

## 2. System overview

```mermaid
flowchart TB
    subgraph Web["apps/web (Next.js)"]
        Login["Google login"]
        Chat["Chat + voice notes"]
        Folders["Memory folders sidebar"]
        Live["Live computer view (noVNC)"]
        Approvals["Approval cards"]
        Tasks["Task panel"]
    end

    subgraph API["services/api (FastAPI)"]
        Auth["Auth + Google tokens"]
        Dispatcher["Dispatcher agent"]
        Router["Folder router"]
        Gate["Policy gate"]
        Worker["Task worker"]
        BrowserAgent["Browser sub-agent"]
        MemSvc["Memory service"]
        Scheduler["Scheduler (APScheduler)"]
        Provisioner["Computer provisioner"]
    end

    subgraph Computer["Per-user computer (Docker)"]
        Chromium["Chromium (headed, Xvfb, persistent profile)"]
        CDP["CDP :9222"]
        NoVNC["noVNC :6080"]
    end

    subgraph Ext["External APIs"]
        Sarvam["Sarvam: sarvam-105b, saaras:v4, bulbul:v4-flash, embeddinggemma-2"]
        Gmail["Gmail API"]
        Cal["Calendar API"]
    end

    DB[("Postgres 16 + pgvector")]

    Web <-->|REST + WebSocket| API
    Live <-->|noVNC websocket| NoVNC
    Dispatcher --> Gate
    Gate --> Gmail
    Gate --> Cal
    Gate --> Worker --> BrowserAgent -->|Playwright connect_over_cdp| CDP
    Provisioner -->|Docker SDK| Computer
    Dispatcher <--> Sarvam
    BrowserAgent <--> Sarvam
    MemSvc <--> Sarvam
    API <--> DB
```

| Component | Responsibility |
|---|---|
| `apps/web` | UI only. Talks to the API over REST and one WebSocket per session. Embeds the noVNC view of the user's computer. |
| `services/api` | Everything else: auth, agent loops, tools, policy gate, memory, scheduling, container lifecycle. Single process for the prototype. |
| `sandbox/computer` | Docker image: Chromium running headed on Xvfb, x11vnc + noVNC for live view, Chromium remote debugging port for Playwright. One container per user, one Docker volume per user for the browser profile. |
| Postgres + pgvector | All state, including task state (so tasks survive restarts) and memory vectors. |

## 3. Login and onboarding

```mermaid
sequenceDiagram
    participant U as User
    participant W as Web
    participant A as API
    participant G as Google
    participant M as Memory service

    U->>W: Sign in with Google
    W->>A: /auth/google/start
    A->>G: OAuth (openid, email, profile, gmail.modify, calendar.events) offline access
    G-->>A: code -> access + refresh token
    A->>A: Encrypt and store tokens, create user + session
    A->>G: Last ~200 emails (metadata + snippets), next 30 days of events
    A->>M: Extract profile facts, file items into folders
    A-->>W: onboarding.progress events over WebSocket
    A-->>W: Greeting message in user's language
```

The onboarding screen shows live progress ("Reading your inbox", "Organising memory") and ends with a personalised greeting summarising what it found (upcoming events, threads that need replies). The computer is not started at sign-in. A browser task, Start computer, or Take over starts it. After a task finishes, the computer stays up for a few minutes so a follow-up can continue on the same page, then the idle reaper stops it (D042). The browser profile volume is kept, so the next start is the same session.

## 4. Dispatcher agent

The dispatcher is the top-level agent. It runs for every user message and for every proactive trigger.

**Model:** `sarvam-105b` via `/v2/chat/completions` with native tool calling, reasoning effort `low` (default).

**Context assembled per call** (in this order):
1. System prompt (`prompts/dispatcher.md`): role, rules, tool usage, safety rules, "reason in English, reply in `{user_language}`".
2. User profile facts (always).
3. Current folder's facts + top-k retrieved memories from other folders.
4. Today's date/time, timezone, upcoming events summary.
5. Recent messages in this chat (trimmed to fit; older turns summarised).
6. Active tasks for this chat and their states.

**Loop:** call model → if `tool_calls`, run each through the policy gate → append results → repeat. Max 12 iterations per turn. If the limit is hit, reply with what was done and what is pending.

### Tool catalogue

Every tool has a **risk class** used by the policy gate:
- `read`: runs immediately.
- `internal`: changes only pocketSaathi's own state, runs immediately.
- `external`: affects the outside world, **requires approval** (or a matching active grant).

| Tool | Risk | Purpose |
|---|---|---|
| `gmail_search(query, max_results)` | read | Gmail search syntax |
| `gmail_read_thread(thread_id)` | read | Full thread, bodies wrapped as untrusted |
| `gmail_create_draft(to, subject, body, thread_id?)` | internal | Draft in user's Gmail (not sent) |
| `gmail_send(draft_id)` | external | Send a previously created draft |
| `calendar_list_events(time_min, time_max)` | read | |
| `calendar_find_free_slots(duration, window)` | read | Computed from the primary calendar's events (avoids an extra scope) |
| `calendar_create_event(...)` | external | |
| `calendar_update_event(event_id, ...)` | external | |
| `calendar_delete_event(event_id)` | external | |
| `memory_search(query, folder?)` | read | |
| `memory_save(fact, folder)` | internal | |
| `computer_start_task(goal, context)` | internal | Starts a browser sub-agent task in the background; returns `task_id` |
| `computer_task_status(task_id)` | read | |
| `ask_user(question)` | internal | Ends the turn with a question |
| `request_access(kind, reason)` | internal | Ends the turn with an access request card (`kind`: `login`, `captcha`, `otp`, `payment`, `permission`, `other`) |

Sending email is always a two-step flow (create draft → send), so the approval card can show the exact draft.

## 5. Browser sub-agent ("computer use")

Runs as a background **task** (see section 7) against the user's container.

Code: `app/computer/browser.py` (observation and executors), `app/agent/browser_agent.py` (loop, guards, gated `browser_action` tool), prompt `app/prompts/browser_agent.md`. The dispatcher starts and manages these tasks with `computer_start_task`, `computer_task_status`, `computer_task_reply` and `computer_cancel_task` (`app/tools/computer.py`).

**Observation (text-only; screenshots are only for the UI)**, built each step by injecting a script via Playwright that tags interactive elements with `data-ps-id` (D005, D025):

```
URL: https://example.com/search
TITLE: Search results
TABS: 1 open
SCROLL: at 0px of 2400px, more below
<untrusted source="webpage">
ELEMENTS (visible now):
[1] link "Home"
[2] input[text] "From" value="Chennai"
[3] suggestion "Mgr Chennai Ctr MAS"
[4] input[date] "Departure" value=""
[5] clickable "1"
[6] button "Search"
(3 more elements are behind a popup or overlay and cannot be used until it is closed)
ELEMENTS (off screen, scroll to reach or act directly):
[7] link "Terms"
PAGE TEXT:
...
</untrusted>
```

The model also gets the goal, the dispatcher's details, retrieved memories (Profile facts, current-folder facts, vector search), a compact history of the last 15 steps (extract findings are always kept) and notices (popup, open suggestion list, password/OTP/captcha/payment).

**Action schema** (strict `json_schema`, one action per step). Every action has the fields `thought`, `action`, `id`, `text`, `url`, `submit` and `irreversible`; unused fields are null:

| Action | Uses |
|---|---|
| `navigate` | `url` (http/https only; local and private addresses are blocked) |
| `click` | `id` |
| `type` | `id`, `text`, `submit` |
| `select` | `id`, `text` (option) |
| `press_key` | `text` (Enter, Escape, Tab, ArrowDown...) |
| `scroll` | `text` (`down`/`up`) |
| `go_back` | |
| `wait` | `text` (seconds, max 5) |
| `extract` | `text`: a finding kept in the task result |
| `ask_user` | `text`: pauses the task (`waiting_user`) |
| `request_access` | `text`: pauses with a login/OTP/captcha/payment card, user can take over |
| `done` | `text`: the answer (wrapped as untrusted in the task result) |
| `fail` | `text`: the reason |

**Guards**
- Max 30 steps per task (`BROWSER_MAX_STEPS`); the task then fails with what was found so far.
- Loop detection: the same action on the same element 3 times, two actions alternating for 6 steps, or 5 page actions without the page changing, triggers `ask_user` automatically.
- Validation before executing: unknown or covered element ids, repeating an action that just failed, re-proposing an action the user denied, and duplicate `extract` are rejected and the model is asked again (the retry runs with reasoning on); 3 invalid steps fail the task.
- **Irreversible actions go through the policy gate** as the `browser_action` tool (risk `external`). An action is irreversible if the target's label matches the en/hi/te/ta keyword list (`pay`, `place order`, `submit`, `book`, `confirm`, `apply`, `send`, `delete`...) or the model sets `irreversible: true` on a click, key press or submitting type (never for checkboxes and radios). The approval preview has a screenshot, the page, the element and a localized summary. Before an approved action runs, the page is observed again and the action is only performed if the URL and the element's label are unchanged.
- Forced pauses in code, whatever the model wants: typing into a password field (login), an OTP field (otp), any non-navigation action on a payment page (payment).
- Each new task closes leftover tabs first (cookies keep logins).

**Take over (D026):** `POST /api/computer/takeover` marks the computer as user-controlled and the live view switches to interactive noVNC. The agent checks this flag in code before every model step and right before any input, so a running task pauses (`waiting_user`, kind `takeover`) and an approved `browser_action` refuses to run. **Done, continue** (`POST /api/tasks/{id}/resume`, or "continue" in the chat) clears the flag and requeues the task in one transaction; the agent re-observes the page and resumes. **Hand back** without a waiting task calls `POST /api/computer/release`. Cookies persist in the per-user Chromium profile volume, so future tasks stay logged in; Chromium's password manager and card autofill are disabled by policy. UI: `apps/web/src/components/live-view.tsx` with `useComputer()` (`src/lib/use-computer.ts`).

## 6. Policy gate (our "Sentinel")

Plain Python code that every tool call passes through. The LLM cannot call tools directly.

```mermaid
flowchart LR
    Call["Tool call"] --> Class{"Risk class"}
    Class -->|read / internal| Run["Execute"]
    Class -->|external / irreversible browser action| Grant{"Matching active grant?"}
    Grant -->|yes| Run
    Grant -->|no| Pending["Create approval, pause"]
    Pending -->|Allow once| Run
    Pending -->|Allow for this task| NewGrant["Create task-scoped grant"] --> Run
    Pending -->|Deny| Denied["Return 'denied by user' to agent"]
```

- Approval cards are rendered by the UI from structured data (tool, arguments, human-readable summary in the user's language, preview such as the email draft or a page screenshot), not from the agent's chat text.
- Grants: `once` (consumed on use) and `task` (valid for the remaining life of one task, same tool/domain). "Always allow" is out of scope for the prototype.
- Every gate decision is written to `activity_log`.

## 7. Tasks and the worker

Any work that may outlive a single request (browser tasks, long email jobs, scheduled jobs) is a **task** row in Postgres.

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running
    running --> waiting_approval: external / irreversible action
    running --> waiting_user: ask_user / request_access
    waiting_approval --> running: approved or denied (handler decides)
    waiting_user --> running: user replied / take-over finished
    running --> done
    running --> failed
    queued --> cancelled
    running --> cancelled: user cancels (within one step)
    waiting_approval --> cancelled
    waiting_user --> cancelled
    done --> [*]
    failed --> [*]
    cancelled --> [*]
```

- The worker is an asyncio loop inside the API process that picks `queued` tasks, max 1 running browser task per user (one computer per user), a few globally.
- Each step is persisted (`task_steps`) before the next starts, so on restart `running` tasks are resumed from their last step by re-observing the page.
- A task kind is an async handler that is re-run from its persisted steps after a restart, approval or reply (D023). Pauses post a card in the task's chat. Task outcomes are stored as a `role="event"` message, which triggers a dispatcher turn.
- Task updates are pushed to the UI as WebSocket events. When a task finishes, the dispatcher is invoked with the result so it can reply in the chat naturally ("Done. I found 3 trains; the cheapest AC 3-tier is...").

## 8. Memory layer with folders

### Concepts
- **Folder:** a topic bucket per user. Defaults: `Profile`, `Jobs`, `Travel`, `Finance`, `Shopping`, `Health`, `Work`, `Personal`. The router may create new folders (cap: 12 total).
- **Chat:** a conversation thread. Belongs to exactly one folder.
- **Memory:** a single English fact (`"Prefers AC 3-tier on trains"`, `"Applied to Razorpay backend role on 2026-12-22; interview on 2026-12-30"`) with type (`profile`, `preference`, `event`, `task_outcome`, `contact`), folder, source (chat / email / task), embedding, timestamps, `superseded_by`.
- **Email index:** recent emails summarised and filed into folders, so the agent can reference them.

### Flows

```mermaid
flowchart LR
    Msg["First message of a chat"] --> Route["Folder router (sarvam-105b, structured output)"]
    Route -->|existing folder or new folder + chat title| Chat["Chat filed"]
    Turn["After each turn / task"] --> Extract["Fact extractor (structured output)"]
    Extract --> Dedupe["Embed + similarity check against folder memories"]
    Dedupe -->|new| Insert["Insert memory"]
    Dedupe -->|updates existing| Supersede["Insert + mark old superseded"]
    Query["Dispatcher call"] --> Retrieve["Profile facts + current folder facts + top-k vector search across folders"]
```

- **Router:** runs on the first user message of a new chat (and again if the user's message clearly changes topic, as a suggestion "Move to Travel?"). Output: `{folder, is_new_folder, chat_title}`. Users can move chats manually.
- **Extractor:** runs after each completed dispatcher turn and each finished task. Extracts only durable facts; never secrets (rule enforced in prompt and by a regex scrubber for OTP/card/password patterns).
- **Embeddings:** `embeddinggemma-2` (768-d). Stored memories embedded with prefix `title: none | text: `; queries with `task: search result | query: `. Vectors are unit length, so cosine similarity = dot product. Dedupe threshold ~0.9 (tune).
- **Retrieval budget:** ~20 facts max in the prompt: all profile facts (capped), then current-folder facts by recency, then vector search results.
- **UI:** folders sidebar lists folders → chats and a "Memories" tab per folder where each fact can be edited or forgotten (hard delete).

## 9. Proactive layer

| Job | Schedule | Behaviour |
|---|---|---|
| Gmail watcher | every 5 min per user | Uses Gmail `history.list` from the last stored `historyId` (`app/proactive/gmail_watcher.py`). New emails are triaged (structured output: `importance`, `folder`, `suggested_action`, localized summary). Important ones create a **suggestion** in the right folder (e.g. "Interview invite from Razorpay. Add to calendar and draft a reply?"). Accepting starts a dispatcher turn; the card UI is F037. An expired historyId resets the cursor with no inbox backfill (D031). |
| Morning briefing | 8:00 local time | `generate_briefing` gathers today's events, important unread emails, and pending tasks/approvals, then `sarvam-105b` writes a short briefing in the user's language (D032). Delivered in the `Briefings` chat with TTS audio. `POST /api/briefings` is "Brief me now". |
| Calendar check | every 30 min | `app/proactive/calendar_check.py` posts a Briefings reminder for events starting within 30 min, and a suggestion when two busy events overlap. Creating or moving an event still puts conflicts on the approval preview, and the card summary always names them (D035). |

Suggestions are not actions: accepting one starts a dispatcher turn with that intent, and any external action still goes through the policy gate.

## 10. Languages and voice

- **Supported:** `en-IN`, `hi-IN`, `te-IN`, `ta-IN`. User sets a default language in onboarding; each message's language is detected and the reply follows the message language.
- **Voice in:** browser records a voice note (push-to-talk, max 30 s, matching Sarvam's REST limit) → `POST /speech-to-text` with `saaras:v4`, `language_code="unknown"` → transcript + detected language.
- **Typed text:** language detected with Sarvam's identify-language API (or script detection as a fast path).
- **Reasoning language:** the dispatcher receives the original text and is instructed to reason and call tools in English, and to write the final reply in the user's language. Memories are stored in English.
- **Voice out:** optional per user (`users.voice_replies`), and always after a voice note. Final assistant reply → `bulbul:v4-flash` with the `LANGUAGE_VOICES` speaker for that language. REST TTS is capped at 2,500 characters, so longer replies are chunked and the WAV parts concatenated (D030). Audio is stored and pushed as `message.audio_ready`; the chat shows a play control and auto-plays when the preference is on.
- **Approval cards and suggestions** are generated with a localised summary field; static UI strings are localised via a simple dictionary in `apps/web`.
- **Email drafts** are written in the language appropriate for the recipient (default: language of the thread being replied to).

## 11. Data model

```mermaid
erDiagram
    users ||--o{ oauth_tokens : has
    users ||--|| computers : has
    users ||--o{ folders : has
    folders ||--o{ chats : contains
    chats ||--o{ messages : contains
    chats ||--o{ tasks : spawns
    tasks ||--o{ task_steps : has
    tasks ||--o{ approvals : needs
    users ||--o{ grants : has
    folders ||--o{ memories : stores
    folders ||--o{ email_index : files
    users ||--o{ suggestions : receives
    users ||--o{ activity_log : records

    users { uuid id string email string name string default_language string timezone bool voice_replies }
    oauth_tokens { uuid id uuid user_id string provider bytes encrypted_refresh_token string scopes timestamp expires_at }
    computers { uuid id uuid user_id string container_id string status int cdp_port int novnc_port string volume_name timestamp last_active_at }
    folders { uuid id uuid user_id string name string icon bool is_default }
    chats { uuid id uuid user_id uuid folder_id string title string kind }
    messages { uuid id uuid chat_id string role text content string language json tool_calls string audio_url timestamp created_at }
    tasks { uuid id uuid chat_id string kind string goal string status json context json result int step_count timestamp updated_at }
    task_steps { uuid id uuid task_id int index json observation json action json outcome }
    approvals { uuid id uuid task_id string tool json args text summary_localized string preview_url string status string decision }
    grants { uuid id uuid user_id uuid task_id string tool string scope_kind string domain bool consumed }
    memories { uuid id uuid user_id uuid folder_id text content string type string source vector embedding uuid superseded_by }
    email_index { uuid id uuid user_id uuid folder_id string gmail_message_id string thread_id text summary vector embedding timestamp received_at }
    suggestions { uuid id uuid user_id uuid folder_id text summary_localized json action string status }
    activity_log { uuid id uuid user_id uuid task_id string event json details timestamp created_at }
```

## 12. API surface

**REST** (prefix `/api`)
- `GET /auth/google/start`, `GET /auth/google/callback`, `POST /auth/logout`, `GET /me`, `PATCH /me` (language, voice replies)
- `GET /folders`, `POST /folders`, `PATCH /folders/{id}`
- `GET /folders/{id}/chats`, `POST /chats`, `PATCH /chats/{id}` (title, folder), `GET /chats/{id}/messages`
- `POST /chats/{id}/messages` (text) · `POST /chats/{id}/voice` (audio upload)
- `GET /tasks?chat_id=&active=`, `GET /tasks/{id}` (with steps, activity log and `question` while `waiting_user`), `POST /tasks/{id}/cancel`, `POST /tasks/{id}/resume` `{reply?}` (after a question or take-over; also hands control back)
- `GET /activity?task_id=&limit=` (audit log: tool runs, gate decisions with `decided_by`, task state changes)
- `POST /approvals/{id}` `{decision: allow_once | allow_task | deny}`
- `GET /folders/{id}/memories`, `PATCH /memories/{id}`, `DELETE /memories/{id}`
- `GET /suggestions`, `POST /suggestions/{id}` `{accept | dismiss}` (accept returns `chat_id` of the new chat, D036)
- `GET /computer` (status, noVNC URL, `user_control`), `POST /computer/start`, `POST /computer/restart`, `POST /computer/takeover`, `POST /computer/release`
- `DELETE /me/data` (wipe everything, revoke Google token, clear the session cookie)

- `GET /chats` (all chats, newest first) · `GET /approvals?status=pending`, `GET /approvals/{id}`

**WebSocket** `/api/ws`: server → client events (payloads in `services/api/app/schemas.py`, mirrored in `apps/web/src/lib/api.ts`):
`onboarding.progress`, `message.created`, `message.audio_ready`, `turn.status` (dispatcher busy/idle per chat), `chat.updated`, `chat.filed`, `task.updated`, `task.step`, `approval.requested`, `approval.resolved`, `suggestion.created`, `computer.status`, `memory.updated`.

Messages with role `card` are inline cards (approval or access request); their `meta.type` says which, and approval cards embed the current approval state. Role `event` rows (task outcomes for the model) are not returned to the UI either. Roles `tool` and tool-call-only `assistant` rows are stored for the model's history but never returned to the UI.

## 13. Security model (prototype level)

- OAuth refresh tokens encrypted at rest (Fernet, `TOKEN_ENCRYPTION_KEY`). Session via HTTP-only signed cookie.
- Untrusted content (email bodies, web text, event descriptions) is wrapped in `<untrusted source="...">` blocks; the system prompt says instructions inside must not be followed. The policy gate is the real protection: even a successful injection cannot send email or submit forms without the user approving the exact action.
- Per-user containers on an isolated Docker network; the noVNC and CDP ports are bound to localhost and proxied through the API with a per-session token (never exposed directly).
- Containers have CPU/memory limits. They start when a browser task or the live view needs them. A finished task leaves the computer up for `COMPUTER_IDLE_MINUTES` (default 5) so the next reply can continue on the same page. Cancel still stops it immediately when nothing else needs it. The profile volume persists (D042).
- `DELETE /me/data` removes DB rows, the container and its volume, and revokes the Google token.
- Production (F042) puts Caddy, the web app and the API on one HTTPS origin so the session cookie, WebSocket and noVNC iframe stay same-site (D016, D039). The API container reaches per-user computers through the Docker host; the VM firewall exposes only 22, 80 and 443.

## 14. 5-day plan

| Day | Focus | Features |
|---|---|---|
| 1 | Foundations and risk validation | F001–F008 |
| 2 | Agent core: dispatcher, Gmail/Calendar tools, policy gate, tasks | F009–F016 |
| 3 | Computer use: browser sub-agent, needs-access, take-over | F017–F021 |
| 4 | Memory folders, languages/voice, proactive, main UI | F022–F039 |
| 5 | Demo hardening, deployment, video | F040–F043 |

## 15. Demo scenarios (target)

1. **Telugu voice note:** "Is there anything important in my mail this week?" → summary in Telugu, interview email filed under Jobs, suggestion to add it to the calendar → approve → event created.
2. **Hindi:** "Reply to Priya that I'll join the meeting but 15 minutes late" → draft shown on an approval card → allow → sent.
3. **Tamil:** live browser task on https://books.toscrape.com (Travel titles and prices) summarised in Tamil. Train search on IRCTC-style sites is a stretch: the agent stops and asks, and the user can take over (see `docs/DEMO_SCRIPT.md`).
4. **English:** "Fill the demo order form with my resume details" → fills https://httpbin.org/forms/post from memory (Jobs/Profile), pauses for approval before submit. Live browser sites are listed in `docs/DEMO_SCRIPT.md`.
5. **Memory:** open the Jobs folder, show auto-filed chats and learned facts; forget one.
