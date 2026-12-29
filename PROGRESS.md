# Progress

Running log of work on pocketSaathi. Newest session at the top. Every agent session must add an entry before ending (see `AGENTS.md`).

## Current status

- **Phase:** Day 5 demo hardening. Complete: F001–F042, F044–F046. F043 is in progress.
- **Next steps:** Fill the final hackathon form when Discord publishes it (F043). Public URL: https://35-187-241-106.sslip.io. Backup video: `docs/demo/pocketsaathi-demo.mp4`. Google OAuth is still in Testing mode, so each new user must be added as a test user. The VM is now `e2-standard-2`.
- **Hackathon timeline:** 5 days. Day plan is in `docs/ARCHITECTURE.md` section 11 and in each feature's `day` field.
- **Known risks:**
  - Sarvam 105B reliability on multi-step browser control. Mitigation: text-based page observation, step limits, stop-and-ask behaviour, Gmail/Calendar via APIs not the browser. Validate on Day 1 (`F005`).
  - Google OAuth in Testing mode: test users must be added manually, and consent expires after 7 days. Re-login before the demo.
  - Bot detection / captchas on popular sites. Demo tasks should use sites that work, with take-over for logins.

## Session log

### 2026-12-29: Downsize the public VM and keep the same URL
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** none (cost)
- **Done:**
  - Stopped VM `pocketsaathi`, changed it from `e2-standard-4` to `e2-standard-2`, and started it again. The reserved IP `35.187.241.106` and the sslip.io URL stayed the same.
  - Left the VM in Singapore. Moving to Mumbai would change the IP, the public URL, and the Google OAuth callback, for only a small price difference.
- **Verified by:** After boot, `/api/health` returned `{"status":"ok","db":"ok"}`, the landing page returned 200, Google start still redirected to the public callback, and the signed-in `/app` loaded. Start computer brought the panel to Ready with the live view connected. With the computer running, memory use was about 1.2 GB of 7.7 GB.
- **Next steps:**
  - Add any new users as Google OAuth test users before they sign in.
- **Blockers / notes for next agent:**
  - Each computer is capped at 1 CPU and 2 GB. Two computers at once will fill this VM; that is enough for testing from India.

### 2026-12-29: Deploy latest stack to the public GCP VM
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F046 (already complete; deploy only)
- **Done:**
  - Confirmed the existing GCP host is still the right place to serve the app: VM `pocketsaathi` in `pocketsaathi-518914`, HTTPS via Caddy on `https://35-187-241-106.sslip.io`. Vercel cannot host the per-user Docker computers, Docker socket, or same-origin noVNC/WebSocket stack.
  - Copied the working tree to the VM without overwriting `.env`, set `COMPUTER_IDLE_MINUTES=5`, rebuilt the API image, and restarted the stack.
- **Verified by:** `curl https://35-187-241-106.sslip.io/api/health` returned `{"status":"ok","db":"ok"}`. Landing page 200. Google start redirects to the public callback. Signed-in `/app` loaded after the restart, with the computer Sleeping and Start computer available. API container has the F046 login-wall pause and idle timeout 5.
- **Next steps:**
  - Add any new users as Google OAuth test users before they sign in.
  - Optional: point a real domain at the VM if a nicer public URL is wanted.
  - F043 when the Discord submission form is published.
- **Blockers / notes for next agent:**
  - F046 is deployed on the VM but still uncommitted locally.
  - Google consent still names `sslip.io`. Restricted Gmail scopes cannot go to Production without Google verification.
  - SSH: `gcloud compute ssh pocketsaathi --project=pocketsaathi-518914 --zone=asia-southeast1-b`. App dir: `~/pocketsaathi`.

### 2026-12-29: Keep the computer through a login follow-up
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F046 (complete)
- **Done:**
  - A finished or failed browser task no longer stops the computer. The idle clock starts then, and the reaper stops an unused computer after 5 minutes (D042).
  - Cancel still stops the computer immediately when nothing else needs it. A waiting task, a running task, and a take-over keep it up.
  - If the browser agent tries to finish on a login, OTP, or payment wall, the task pauses instead of ending, so the next reply continues on the same page.
- **Verified by:** `make test` 174 passed; ruff clean. The live VM still has the previous immediate-stop behaviour until this is deployed.
- **Next steps:**
  - Deploy to the VM if the user wants to retest Wellfound login on the public URL.
  - F043 when the Discord submission form is published.
- **Blockers / notes for next agent:**
  - Production `.env` on the VM may still have `COMPUTER_IDLE_MINUTES=30`. Set it to 5 when deploying, without overwriting the rest of `.env`.
  - F043 stays in progress until the Discord submission form is filled.

### 2026-12-29: Deploy F045 to the public VM
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F045 (already complete; deploy only)
- **Done:**
  - Pushed F045 (`b908916`) and copied the working tree to the VM without overwriting `.env`.
  - The first restart failed because the macOS tar copy left `._*` AppleDouble files, and Alembic tried to load them as migrations. Removed those files, added `**/._*` to `.dockerignore`, rebuilt, and restarted.
- **Verified by:** `curl https://35-187-241-106.sslip.io/api/health` returned `{"status":"ok","db":"ok"}`. The signed-in `/app` page loaded, and the computer panel showed Sleeping with Start computer. Sign-in on the VM no longer calls `ensure_computer`.
- **Next steps:**
  - F043 when the Discord submission form is published.
- **Blockers / notes for next agent:**
  - Future copies from this Mac should use `COPYFILE_DISABLE=1 tar` so AppleDouble files are not created.
  - F043 stays in progress until the Discord submission form is filled.

### 2026-12-28: Start the computer only when a task needs it
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F045 (complete)
- **Done:**
  - Sign-in and onboarding no longer start the container (D041).
  - A browser task, Start computer, or Take over still calls ensure_computer. The profile volume is unchanged, so cookies survive a stop.
  - The container stops when a computer task finishes, fails, or is cancelled, and when the user hands control back with nothing left to do. It stays up while the user is in control or another computer task is queued, running, or waiting.
  - The 30-minute idle reaper still stops a computer left ready, including one that has been waiting, and leaves a taken-over computer or a queued/running task alone. An open live view no longer resets that clock.
- **Verified by:** tests/test_computer_lifecycle.py, tests/test_worker.py, tests/test_watchdog.py, tests/test_browser_agent.py (15 passed), ruff clean, web tsc clean. Onboarding was not click-tested.
- **Next steps:**
  - F043 when the Discord submission form is published.
- **Blockers / notes for next agent:**
  - F043 stays in progress until the Discord submission form is filled.

### 2026-12-28: Backup demo video, README and submission notes
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F043 (in_progress)
- **Done:**
  - Seeded labelled demo data, recorded a 2 min 15 s backup video of the demo script, and saved screenshots under `docs/screenshots/`.
  - README now links the live URL, video, screenshots, Sarvam products and known limitations. `docs/SUBMISSION.md` has the form copy.
  - Cleaned up the demo seed afterwards.
- **Verified by:** Video duration 134.6 s. Extracted frames and screenshots show the mail summary, approval card, Tamil books task with titles and prices, Jobs memories, and the five-step Sarvam pipeline. `make lint` after formatting the recorder script.
- **Next steps:**
  - When Discord posts the final submission form, paste the values from `docs/SUBMISSION.md` using the Luma registration email.
  - Fill the Discord submission form when it is published.
- **Blockers / notes for next agent:**
  - F043 stays `in_progress` until the submission form is filled. The FAQ says that form is shared on Discord before Dec 30.
  - Google consent on the public URL still says sslip.io.
  - Keep live Gmail checks scoped to `pocketSaathi demo:` or `pocketSaathi test:` mail.
  - Unset sandbox `PLAYWRIGHT_BROWSERS_PATH` before `make test`.

### 2026-12-28: Public sign-in and demo on the judging URL
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F042 (complete)
- **Done:**
  - Confirmed Google now accepts `https://35-187-241-106.sslip.io/api/auth/google/callback`.
  - Signed in on the public URL, finished onboarding, and reached `/app` with the computer Ready.
  - Ran a demo: asked the agent to open example.com and report the heading. The computer opened the page; after one stuck-scroll pause and a user reply, the task finished with "Example Domain".
- **Verified by:** Browser flow on https://35-187-241-106.sslip.io from landing page through Google consent, onboarding, and the completed task. `/api/health` still `{"status":"ok","db":"ok"}`.
- **Next steps:**
  - F043 backup video and submission.
- **Blockers / notes for next agent:**
  - Google consent currently says "sslip.io wants to access your Google Account" because that is the public host.
  - The example.com demo needed a nudge after the browser agent looped on scrolls. Prefer the DEMO_SCRIPT sites for judging.
  - SSH: `gcloud compute ssh pocketsaathi --project=pocketsaathi-518914 --zone=asia-southeast1-b`. App dir: `~/pocketsaathi`.
  - Work is uncommitted; commit only if the user asks.

### 2026-12-28: Public VM deploy in the pocketSaathi GCP project
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F042 (in_progress)
- **Done:**
  - Used GCP project `pocketsaathi-518914`. Enabled Compute and DNS, reserved static IP `35.187.241.106`, opened 80/443, and created VM `pocketsaathi` (`e2-standard-4`, `asia-southeast1-b`).
  - The project has no domain, so the public name is `35-187-241-106.sslip.io` (D040). Caddy obtained a Let's Encrypt certificate.
  - Installed `libatomic1` in the API image so Playwright can start. Copied the working tree to the VM and started the production stack.
- **Verified by:** `curl https://35-187-241-106.sslip.io/api/health` → `{"status":"ok","db":"ok"}`. Landing page 200 in the browser. Ports 8000 and 5432 are closed from the internet. Playwright driver starts in the API container. Google still returns `redirect_uri_mismatch` for the public callback.
- **Next steps:**
  - Add Google origin `https://35-187-241-106.sslip.io` and redirect `https://35-187-241-106.sslip.io/api/auth/google/callback` on the OAuth client in project pocketSaathi.
  - Sign in on the public URL and run a demo scenario.
- **Blockers / notes for next agent:**
  - Cloud Console JavaScript did not load in the automation browser, and Computer Use lacks Accessibility/Screen Recording, so the OAuth client could not be edited from this session.
  - SSH: `gcloud compute ssh pocketsaathi --project=pocketsaathi-518914 --zone=asia-southeast1-b`. App dir on the VM: `~/pocketsaathi`.
  - Work is uncommitted; commit only if the user asks.

### 2026-12-28: Browser tasks fail in the production API image
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F042 (in_progress)
- **Done:**
  - Investigated the user's Wellfound and Naukri login attempts on `http://localhost`. Three browser tasks failed in about 150 ms with the generic "something went wrong" message.
  - Root cause: the production API image (`python:3.12-slim-bookworm`) is missing `libatomic.so.1`, so Playwright's Node driver cannot start. The computer itself stayed Ready and noVNC still worked.
- **Verified by:** API logs `Task ... crashed` with `playwright/driver/node: error while loading shared libraries: libatomic.so.1`. `ldd` inside `pocketsaathi-api-1` shows `libatomic.so.1 => not found`.
- **Next steps:**
  - Install `libatomic1` in `services/api/Dockerfile`, rebuild the API image, and retry a browser task.
  - Then finish F042 on a public HTTPS URL.
- **Blockers / notes for next agent:**
  - Local `make api` is unaffected; this only hits the Docker API image.
  - After Playwright starts, Google may still block sign-in inside the agent Chromium. That was not reached in this attempt.
  - Work is uncommitted; commit only if the user asks.

### 2026-12-28: Local Google sign-in on the production stack
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F042 (in_progress)
- **Done:**
  - Rechecked Google OAuth: `http://localhost/api/auth/google/callback` is now accepted, and `http://localhost:8000/api/auth/google/callback` still works.
  - Signed in on `http://localhost` with Google, finished onboarding, and landed on `/app`.
  - Computer showed Ready and the noVNC live view connected. A new chat got a Sarvam reply describing Gmail, Calendar, and browser help.
- **Verified by:** Browser flow on `http://localhost`: Google account chooser and consent, then `/onboarding` and `/app?welcome=1`. Chat reply arrived after "What can you help me with?". `GET /api/health` still `{"status":"ok","db":"ok"}`.
- **Next steps:**
  - Create a DNS name and VM, add the HTTPS origin and callback, then sign in and run a demo scenario on the public URL.
- **Blockers / notes for next agent:**
  - F042 acceptance still needs a public URL. GCP project `personal-projects-477710` had no VMs in the previous check.
  - Local prod stack is still running on port 80. Recreate with `PUBLIC_ORIGIN` and `CADDY_SITE_ADDRESS` set.
  - Keep live Gmail checks scoped to `pocketSaathi demo:` or `pocketSaathi test:` mail.
  - Unset sandbox `PLAYWRIGHT_BROWSERS_PATH` before `make test`.
  - Work is uncommitted; commit only if the user asks.

### 2026-12-28: Local production stack smoke test
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F042 (in_progress)
- **Done:**
  - Built and started `docker-compose.prod.yml` on this Mac at `http://localhost`. Health, landing page, and Caddy `/api` routing worked.
  - Google sign-in from that origin failed: Google returned `redirect_uri_mismatch` for `http://localhost/api/auth/google/callback`. The existing registered URI is still only `http://localhost:8000/api/auth/google/callback`.
  - Computer start first failed because Chromium CDP rejects Host `host.docker.internal`. The API now resolves `COMPUTER_HOST` to an IP (D039). After that, the computer became Ready and noVNC HTML loaded through Caddy.
  - A throwaway user got a Sarvam chat reply through the prod stack, then was deleted with `DELETE /api/me/data`.
- **Verified by:** `curl http://localhost/api/health` → `{"status":"ok","db":"ok"}`. Computer Ready + noVNC 200. Chat reply "Hello! How can I help you today?". `make test` 163 passed, `make lint` clean.
- **Next steps:**
  - Add Google origin `http://localhost` and redirect `http://localhost/api/auth/google/callback`, then sign in on the local prod stack.
  - Create a DNS name and VM, then repeat sign-in and a demo scenario on the public HTTPS URL.
- **Blockers / notes for next agent:**
  - F042 acceptance still needs a public URL. GCP project `personal-projects-477710` currently has no VMs.
  - Local prod stack is still running (`docker compose -f docker-compose.prod.yml`). Recreate with `PUBLIC_ORIGIN` and `CADDY_SITE_ADDRESS` set; `ps` without those vars prints blank-origin warnings.
  - Keep live Gmail checks scoped to `pocketSaathi demo:` or `pocketSaathi test:` mail.
  - Unset sandbox `PLAYWRIGHT_BROWSERS_PATH` before `make test`.
  - Work is uncommitted; commit only if the user asks.

### 2026-12-28: Production deploy stack
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F042 (in_progress)
- **Done:**
  - Added `docker-compose.prod.yml` (Postgres, API, web, Caddy), API and web Dockerfiles, and `deploy/Caddyfile` so one HTTPS origin serves the app, `/api`, WebSockets and noVNC (D039).
  - The API can run in Docker: `COMPUTER_HOST` / `COMPUTER_PUBLISH_HOST`, CDP websocket URL rewrite, and `docs/DEPLOY.md` with Google OAuth and firewall steps.
  - `make prod-up` / `prod-down` and `.env.example` production variables.
- **Verified by:** `make test` 163 passed, `make lint` clean. `docker compose -f docker-compose.prod.yml config` and Caddyfile validation succeeded. Local `compose up` did not finish (see blockers).
- **Next steps:**
  - Recover Docker Desktop, smoke-test the prod stack locally, then deploy to a VM with a DNS name.
  - Add the deployed Google origin and redirect URI, add judge test users, sign in on the public URL and run a demo scenario.
  - Then F043 backup video and submission.
- **Blockers / notes for next agent:**
  - F042 acceptance needs a public URL. There is no VM or domain in this session, and `gcloud` auth needs an interactive login.
  - The Mac disk filled during the first image build (~1 GB free). Docker then returned containerd I/O errors. Docker Desktop was restarted; afterwards `docker info` hung. Ask the user to open Docker Desktop and clear any prompt, then retry `make prod-up`.
  - Keep live Gmail checks scoped to `pocketSaathi demo:` or `pocketSaathi test:` mail on this personal inbox.
  - Unset sandbox `PLAYWRIGHT_BROWSERS_PATH` before `make test`.
  - Work is uncommitted; commit only if the user asks.

### 2026-12-28: Error handling and graceful failure
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F041 (complete)
- **Done:**
  - Failures map to localized messages and a recovery path (`retry`, `google`, `computer`) in `app/errors.py` (D038). Turn errors, voice STT, briefings, computer start and policy-gate Google expiry use those strings instead of raw API or Docker text.
  - Sarvam SDK calls time out at 60s, Google calls at 30s, computer start at 90s. A scheduler watchdog fails `running` tasks idle longer than `TASK_STUCK_MINUTES` (default 8) and leaves waiting tasks alone.
  - Web app has `error.tsx` / `global-error.tsx`, a Google reconnect banner, recovery buttons on error chat messages, and a friendly computer-not-ready state with Start computer.
- **Verified by:** `make test` 161 passed, `make lint` clean. Live throwaway user: invalid Sarvam key produced the bad-key message; expired Google token showed the reconnect banner and briefing 401 text; stopped computer showed the friendly error and Start computer restored Ready. Throwaway user and computer were deleted afterwards.
- **Next steps:**
  - F042 deployment (P1), then F043 backup video and submission.
- **Blockers / notes for next agent:**
  - Keep live Gmail checks scoped to `pocketSaathi demo:` or `pocketSaathi test:` mail on this personal inbox.
  - Do not restart the live API with a bad Sarvam key; simulate key failure with a throwaway client.
  - Unset sandbox `PLAYWRIGHT_BROWSERS_PATH` before `make test`.

### 2026-12-28: Demo script and seed data
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F040 (complete)
- **Done:**
  - `scripts/seed_demo.py` seeds labelled demo mail, calendar events and memories, polls the watcher, and cleans up afterwards (D037). From addresses use example.com so inserts are not skipped as SENT; Reply-To is the signed-in mailbox.
  - `docs/DEMO_SCRIPT.md` documents browser sites, prompts in en/hi/te/ta, expected outcomes and fallbacks. `scripts/demo_run.py` rehearses the five scenarios with Gmail queries scoped to the demo prefix.
  - Dispatcher and browser prompts now tell the agent to submit when the user asked, because the approval card is the confirmation. The extractor no longer stores a guessed "ask before submit" preference.
- **Verified by:** `scripts/demo_run.py --runs 3` passed three consecutive rehearsals. `make test` 152 passed, `make lint` clean. Demo mail, events and memories were cleaned up afterwards.
- **Next steps:**
  - F041 error handling and graceful failure.
- **Blockers / notes for next agent:**
  - Keep live Gmail checks scoped to `pocketSaathi demo:` or `pocketSaathi test:` mail on this personal inbox.
  - IRCTC/erail date pickers are still unreliable; use the seeded train email or take-over.
  - Unset sandbox `PLAYWRIGHT_BROWSERS_PATH` before `make test`.

### 2026-12-28: Task panel and settings
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F038 (complete), F039 (complete)
- **Done:**
  - Task pane lists a chat's tasks with status chips, live steps (thought, action, outcome, thumbnail), the activity log, and Cancel for active tasks.
  - Settings page: language, voice replies, reconnect Google, restart computer, and delete-all-data. `DELETE /api/me/data` revokes Google, removes the computer, wipes DB rows and signs the user out.
- **Verified by:** `make test` 152 passed, `make lint` clean. Live books.toscrape.com task showed Step 1 then Step 2 without refresh, plus a thumbnail; Cancel marked it Cancelled. Throwaway user switched Settings to Hindi, enabled voice replies, deleted data, landed on `/`, and `/api/me` returned 401.
- **Next steps:**
  - F040 demo script and seed data.
- **Blockers / notes for next agent:**
  - Day 4 work is committed with this session.
  - Unset sandbox `PLAYWRIGHT_BROWSERS_PATH` before `make test`; Chromium lives in `~/Library/Caches/ms-playwright`.
  - Live checks must keep using throwaway users or labelled `pocketSaathi test:` mail, not the personal inbox.

### 2026-12-28: Approval, access and suggestion cards
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F037 (complete)
- **Done:**
  - Chat now renders approval cards with localized summaries, draft/event/screenshot previews, and Allow once / Allow for this task / Deny.
  - Access and question cards have Take over / Reply / Cancel. Suggestions appear above the chat with Accept / Dismiss. Resolved cards keep their final state.
  - Accepting a suggestion returns `chat_id`, publishes `chat.updated`, and opens the new chat (D036).
- **Verified by:** `make test` 150 passed, `make lint` clean. Throwaway signed-in user denied an email approval (preview + Denied), cancelled a login card, focused the composer from a question Reply, dismissed and accepted suggestions (Accept opened the new chat), and Take over started the computer with the in-control banner.
- **Next steps:**
  - F038 task panel with live steps, then F039 settings.
- **Blockers / notes for next agent:**
  - Day 4 work through F037 is still uncommitted.
  - Unset sandbox `PLAYWRIGHT_BROWSERS_PATH` before `make test`; Chromium lives in `~/Library/Caches/ms-playwright`.
  - One browser-agent test (`test_runs_to_done_with_steps_screenshots_and_wrapped_result`) flaked once on `scheduled == [chat.id]` and passed on retry and on a full re-run.

### 2026-12-28: Calendar reminders and conflict warnings
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F033 (complete)
- **Done:**
  - Added a calendar check job that posts Briefings reminders for events starting within 30 minutes and creates a suggestion when two busy events overlap (D035).
  - Calendar create/update approval cards now always include a localized conflict warning, and the chat UI shows that warning from the preview.
- **Verified by:** `make test` 150 passed, `make lint` clean. Live `scripts/calendar_check.py` created labelled overlapping events; the approval summary named both titles, and a reminder plus overlap suggestion appeared. A throwaway signed-in user saw the conflict warning on the approval card. Labelled events were deleted afterwards.
- **Next steps:**
  - F037 approval, access and suggestion cards, then F038 task panel.
- **Blockers / notes for next agent:**
  - F033 and earlier Day 4 work are still uncommitted.
  - Suggestion cards themselves are still F037; overlap suggestions already store `summary_localized`.
  - Unset sandbox `PLAYWRIGHT_BROWSERS_PATH` before `make test`; Chromium lives in `~/Library/Caches/ms-playwright`.

### 2026-12-28: Localised UI strings
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F030 (complete)
- **Done:**
  - Added `apps/web/src/lib/i18n.ts` for en, hi, te and ta, and wired the app, onboarding, chat, memories, computer and task panels to it.
  - Settings language switcher saves `default_language`. Approval cards render `summary_localized`; access cards keep the backend reason and add a localized kind label.
- **Verified by:** `make lint` clean. Throwaway signed-in user switched English, Hindi, Telugu and Tamil; static strings and the approval card label changed, and the Hindi summary stayed on the card.
- **Next steps:**
  - F037 approval, access and suggestion cards, then F038 task panel.
- **Blockers / notes for next agent:**
  - F030 and earlier Day 4 UI work are still uncommitted.
  - Suggestion cards themselves are F037; they already store `summary_localized`.

### 2026-12-28: Memory UI
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F026 (complete)
- **Done:**
  - Memory list/edit/forget API. Editing re-embeds the fact; forgetting deletes the superseded chain so old facts cannot come back (D034).
  - Folder sidebar shows icons, unfiled chats, a move menu, and a Memories view per folder with inline edit and forget. `chat.filed` and `memory.updated` refresh the UI.
- **Verified by:** `make test` 145 passed, `make lint` clean. Throwaway signed-in user edited and forgot a Travel fact; a new chat appeared under Personal within 2 seconds. Memories also opened from the folder drawer at 390px.
- **Next steps:**
  - F030 localised UI strings, then F037 approval cards and F038 task panel.
- **Blockers / notes for next agent:**
  - F026, and the earlier F035/F036 work, are still uncommitted.
  - Live filing checks should use a harmless first message so the dispatcher does not start a browser task.

### 2026-12-28: Onboarding and main layout
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F035 (complete), F036 (complete)
- **Done:**
  - Onboarding saves language and voice, then shows live setup progress and opens Briefings with the greeting (D033).
  - `/app` is a three-pane layout: folders and chats, chat, and a Computer/Task panel. Narrow windows use drawers. `useEvents()` shares the WebSocket.
- **Verified by:** `make test` 142 passed (F035), `make lint` clean. Throwaway signed-in user: Continue reached the Briefings greeting; at 1280px the three panes worked and a message posted outside the page appeared without refresh; at 390px the folder and computer drawers opened.
- **Next steps:**
  - F037 approval and suggestion cards, then F026 and F038.
- **Blockers / notes for next agent:**
  - Real Google sign-in was not repeated.
  - F035 and F036 are uncommitted.

### 2026-12-28: Briefing and landing
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F032 (complete), F034 (complete)
- **Done:**
  - Morning briefing gathers today's events, unread mail, and pending work, writes a localized briefing, posts it in Briefings with TTS, and exposes Brief me now (D032).
  - Landing page redirects signed-in users to onboarding or the app.
- **Verified by:** `make test` (139 passed), `make lint` clean; live `scripts/briefing_check.py` English briefing with audio mentioning labelled test mail; landing page in the browser; signed-in `/` redirects to `/app`.
- **Next steps:**
  - F035 onboarding progress screen, then F036 three-pane UI.
- **Blockers / notes for next agent:**
  - Live briefing checks should keep inbox context scoped to `pocketSaathi test:` mail.
  - Automation browser is logged out, so Brief me now was not click-tested in a signed-in session.
  - Day 4 work is ready to commit.

### 2026-12-28: Gmail watcher and suggestions
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F031 (complete)
- **Done:**
  - APScheduler Gmail watcher (`app/proactive/`) polls `history.list` from `users.gmail_history_id`.
  - New mail is triaged, indexed, and high-importance items become suggestions with a localized summary.
  - `GET /api/suggestions`, `POST /api/suggestions/{id}` accept/dismiss; accept starts a dispatcher turn in the folder (D031).
- **Verified by:** `make test` (136 passed), `make lint` clean; live `scripts/watcher_check.py` saw a labelled interview invite on `history.list` and classified it Jobs/high.
- **Next steps:**
  - F032 morning briefing (needs TTS from F029).
  - Then F034–F036 UI. Suggestion cards render in F037.
- **Blockers / notes for next agent:**
  - Live watcher checks must stay scoped to labelled `pocketSaathi test:` mail.
  - The signed-in user's `gmail_history_id` was missing; the live check used the current mailbox cursor and the cursor was then stored without indexing the inbox.
  - Day 4 work is still uncommitted.

### 2026-12-28: Voice replies out
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F029 (complete)
- **Done:**
  - Assistant replies are spoken with `bulbul:v4-flash` when `voice_replies` is on or the latest user message was a voice note (D030).
  - Long replies are chunked under the 2,500-character REST limit; WAV parts are concatenated and stored under `MEDIA_DIR/tts`.
  - `message.audio_ready` updates the chat; Speak replies toggle, play controls, and auto-play when the preference is on.
- **Verified by:** `make test` (131 passed), `make lint` clean; live `scripts/tts_check.py` 4/4 languages plus a chunked join and a chat reply with WAV audio in 2.2 s.
- **Next steps:**
  - F031 Gmail watcher. Live checks must stay scoped to labelled `pocketSaathi test:` mail.
  - Then F034–F036 UI.
- **Blockers / notes for next agent:**
  - Automation browser was logged out, so Speak replies / auto-play were not click-tested in a signed-in session.
  - Day 4 work (F022–F025, F028, F029) is still uncommitted.
  - Unset sandbox `PLAYWRIGHT_BROWSERS_PATH` before `make test`; Chromium lives in `~/Library/Caches/ms-playwright`.

### 2026-12-28: Voice notes in
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F028 (complete)
- **Done:**
  - `POST /api/chats/{id}/voice` + owner-only audio GET; STT `saaras:v4` with `language_code=unknown`.
  - `/app` now has a simple chat panel with Speak, 30 s auto-stop, transcript bubbles and play.
- **Verified by:** `make test` (123 passed), `make lint` clean; live `scripts/voice_check.py` 4/4 languages transcribed and answered in the same language.
- **Next steps:**
  - F029 TTS replies, then F034–F036 UI.
- **Blockers / notes for next agent:**
  - Automation browser was logged out, so the Speak button was not click-tested in a signed-in session.
  - Day 4 work (F022–F025, F028) is still uncommitted.

### 2026-12-28: Onboarding indexer
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F025 (complete)
- **Done:**
  - `app/memory/indexer.py`: after sign-in, fetch recent Gmail metadata + snippets and 30 days of calendar, batch-triage emails into `email_index`, extract profile facts, store `gmail_history_id`, emit `onboarding.progress`, post a greeting in Briefings.
  - `GET /api/onboarding` and `POST /api/onboarding/start`. Decision D029.
  - Live checks stay scoped to labelled `pocketSaathi test:` mail.
- **Verified by:** `make test` (121 passed), `make lint` clean; live `scripts/onboarding_check.py` filed 4/4 test emails (Jobs/Travel/Finance/Work), greeting mentioned the interview and invoice, 4.1 s.
- **Next steps:**
  - F028 voice notes in (STT). Then F034–F036 UI.
- **Blockers / notes for next agent:**
  - Do not run the indexer unscoped against the user's personal inbox during development checks.
  - F022–F025 are implemented but still uncommitted, together with earlier Day 4 memory work.
  - Tests need `pocketsaathi_test`. Playwright Chromium is in `~/Library/Caches/ms-playwright`.

### 2026-12-28: Memory retrieval
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F022 (complete), F023 (complete), F024 (complete)
- **Done:**
  - F022 folder router, F023 extraction/dedupe (see previous entries from this session).
  - F024: `retrieve()` fills the dispatcher `{memories}` slot and a browser-agent MEMORIES block; `memory_search` tool; superseded memories excluded.
- **Verified by:** `make test` (119 passed), `make lint` clean; live retrieve_check; live dispatcher used the Travel preference; live Jobs browser task filled httpbin form fields from Profile memory (name + address) without submitting.
- **Next steps:**
  - F025 onboarding indexer. Seed labelled test emails first; do not index the user's personal inbox unscoped.
  - Then F028 voice notes and F036 main UI.
- **Blockers / notes for next agent:**
  - Tests need `pocketsaathi_test`. Playwright Chromium is in `~/Library/Caches/ms-playwright`; unset any sandbox `PLAYWRIGHT_BROWSERS_PATH` before `make test`.
  - Browser tasks now cache retrieved memories on `task.context.memories` for the rest of the run.

### 2026-12-28: Memory extraction and folder router
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F022 (complete), F023 (complete)
- **Done:**
  - F022: `app/memory/router.py` files a new chat on its first message and titles it; topic-shift every 4 user messages suggests a move without applying it; PATCH emits `chat.filed`. Routing runs at the start of the dispatcher turn (D028).
  - F023: extractor after each turn, `memory_save` tool, secret scrubber, similarity-prefix dedupe (skip or supersede at 0.9). Dispatcher prompt tells the model to save lasting facts and never secrets.
- **Verified by:** `make test` (116 passed), `make lint` clean; live `scripts/route_samples.py` 10/10; live `scripts/memory_check.py` plus a live extract of "Remember my PIN code is 500081" (one Profile memory, no duplicate on repeat).
- **Next steps:**
  - F024 retrieval into the dispatcher and browser-agent `{memories}` slots, plus `memory_search`.
- **Blockers / notes for next agent:**
  - Same as earlier: tests need `pocketsaathi_test`; Playwright Chromium must be on `PLAYWRIGHT_BROWSERS_PATH` (this machine uses `~/Library/Caches/ms-playwright`).
  - Card numbers are stored only as `[card withheld]`; OTPs are dropped entirely.

### 2026-12-28: Folder router
- **Agent:** Grok 4.7 (Grok Build)
- **Features worked on:** F022 (complete)
- **Done:**
  - `app/memory/router.py`: first-message folder + English title via `sarvam-105b` json_schema (reasoning off); cap of 12 folders; Personal fallback if the model call fails.
  - Topic-shift check every 4 user messages posts a localized `folder_move` card and does not auto-move.
  - Routing runs at the start of the dispatcher turn (D028). PATCH move emits `chat.filed`.
  - Tests stub the router so other suites never call live Sarvam.
- **Verified by:** `make test` (111 passed), `make lint` clean; live `scripts/route_samples.py` 10/10 across en/hi/te/ta.
- **Next steps:**
  - F023 memory extraction and dedupe, then F024 retrieval.
- **Blockers / notes for next agent:**
  - Same as the previous session: tests need `pocketsaathi_test`; demo browser tasks should stay on simple sites.
  - Topic-shift cards are stored for F026/F036 to render; there is no chat UI yet.

<!--
Template (copy for each session):

### YYYY-MM-DD: <short title>
- **Agent:** <model / tool>
- **Features worked on:** F0xx (status → ...)
- **Done:**
  - ...
- **Verified by:** <tests / manual steps>
- **Next steps:**
  - ...
- **Blockers / notes for next agent:**
  - ...
-->

### 2026-12-28: Live view and take-over
- **Agent:** Claude (Grok Build)
- **Features worked on:** F020 (complete)
- **Done:**
  - Take-over flag on the computer (`user_control_since`), enforced by the browser agent before every step and before any input, and by the gated `browser_action` tool (D026). Take over / release endpoints; resuming a browser task hands control back in the same transaction.
  - `/app` live view: view-only noVNC, Take over, "You are in control" banner, Done continue / Hand back, working indicator with the current step. `useComputer()` for the later three-pane layout (F036).
  - Chromium managed policy turns off the password manager and card autofill. Password/OTP text the model tried to type is stored as `(withheld)`.
  - Tailwind v4 was never processed (the turbopack loader was not registered), so every page was unstyled. Fixed in `next.config.ts`.
  - Tests now use `pocketsaathi_test` (D027). With `make api` running, the dev worker had been claiming the tests' browser tasks and starting real computers.
- **Verified by:** `make test` (101 passed), `make lint` clean; live `scripts/takeover_check.py` login 2/2 and mid-task 2/2; UI driven in a real browser (view-only, take-over, hand-back).
- **Next steps:**
  - F022 folder router, F023 memory extraction, F024 retrieval. The browser prompt still has no memories slot content until F024.
- **Blockers / notes for next agent:**
  - `make test` now needs `pocketsaathi_test` (`make test` runs `make test-db` first). Do not point tests at the dev database while the API is running.
  - An action already executing when the user presses Take over still finishes (under a second); nothing new starts after that.
  - Train date pickers still fail; demo browser tasks should stay on simple sites, with take-over for login.

### 2026-12-27 (evening): Day 3 browser agent: observation, sub-agent loop, access pauses, gating
- **Agent:** Claude (Grok Build)
- **Features worked on:** F017 (complete, committed earlier), F018 (complete), F019 (complete), F021 (complete)
- **Done:**
  - F018: `app/agent/browser_agent.py` task kind `browser` with validation, loop guards, compact history and screenshots; dispatcher tools `computer_start_task` / `_status` / `_reply` / `_cancel` (`app/tools/computer.py`); the dispatcher prompt lists unfinished tasks and the next 7 dates; the dispatcher does not restart failed tasks unless asked.
  - F019/F021: forced login/OTP/payment pauses and the irreversible keyword list in code; irreversible steps go through the gate as the hidden `browser_action` tool, with a screenshot preview and a re-check of the page before an approved action runs; a denied action can't be proposed again (D024).
  - Observation made robust on real sites (D025): script-clickable elements (calendar days), `suggestion` rows from autocompletes, captions dropped, uncovered elements win the 150 slots, popups shown as a count, keyup-firing typing, truncation reports, recovery when a form is re-rendered, leftover tabs closed per task.
  - Worker: `start(recover=False)` for dev scripts running next to the API (recovering had requeued the API's live task, so two tasks drove one browser).
  - `scripts/browser_task.py` (runs a task with the real model, blank tab per run, `--approve`), `scripts/live_chat.py` follows task events; the smoke script uses the app's real browser prompt and schema.
- **Verified by:** `make test` (98 passed), `make lint` clean; live runs listed in F018/F019/F021 notes (books 3/3, httpbin form with approval 3/3, deny, GitHub login card, Hindi chat end to end).
- **Next steps:**
  - F020: embed noVNC with take-over; `POST /api/tasks/{id}/resume` already re-runs the agent, which re-observes.
  - F037: render `approval` (with `preview.screenshot_url`) and `task_question` cards (kinds question/login/otp/captcha/payment).
- **Blockers / notes for next agent:**
  - Train sites (IRCTC, erail.in) still fail at the date picker; the agent asks the user instead of hanging. Pick demo tasks on simple sites, or use take-over for the date. `BROWSER_REASONING=true` did not help there.
  - `sarvam-105b` sometimes returns JSON with unescaped quotes in `thought`; `chat_json` retries, but it costs a few seconds.
  - Live tests used fake form data only; don't run agent checks against the user's personal accounts.

### 2026-12-27 (later): Finish Day 2: live view, task worker, activity log
- **Agent:** Claude (Grok Build)
- **Features worked on:** F008 (complete), F014 (complete), F016 (complete)
- **Done:**
  - F008: live view verified through the API proxy (noVNC page + websockify). Image fixes: no fluxbox toolbar/wallpaper, no Chromium "restore pages" or test-flag bubbles. The provisioner now recreates a user's container when the image was rebuilt (D022).
  - F014: `app/worker/` with persistent tasks, an in-process asyncio worker (`SKIP LOCKED` claims, global cap `WORKER_MAX_CONCURRENT`, one exclusive kind per user), resume of `running` tasks on startup, cancel within one step, approval and question pauses that post cards in the chat, and `event` messages that make the dispatcher report outcomes (D023). Routes: `GET /api/tasks`, `GET /api/tasks/{id}`, `POST /api/tasks/{id}/cancel`, `POST /api/tasks/{id}/resume`.
  - F016: `GET /api/tasks/{id}` includes steps and activity log, `GET /api/activity`; `gate.decision` rows now record `decided_by` and `requested_at`.
  - Fixed: publishing a task event right after a commit touched the expired `updated_at` column (async lazy load error); `publish_task` now refreshes first.
- **Verified by:** `make test` (49 passed, incl. 8 worker tests on real Postgres and a dispatcher test for task-finished replies), `make lint` clean, API start/stop with uvicorn.
- **Next steps:**
  - F017 browser observation, then F018 browser sub-agent registered as a task kind with `exclusive_per_user=True`, plus a `computer_start_task` dispatcher tool.
- **Blockers / notes for next agent:**
  - Task handlers must be idempotent per step and wrap page text in their `result` with `wrap_untrusted` (D023).
  - There are no real task kinds yet; `tests/test_worker.py` registers test-only kinds.

### 2026-12-27: Day 2 agent core: chat API, dispatcher, Gmail/Calendar tools, policy gate
- **Agent:** Claude (Grok Build)
- **Features worked on:** F006 (complete), F009 (complete), F010 (complete), F011 (complete), F012 (complete), F013 (complete), F015 (complete), F027 (complete), F008 (still in_progress), F016 (notes only)
- **Done:**
  - F006 verified with the real sign-in from 2026-12-26: `/api/me`, encrypted refresh token, Gmail + Calendar calls.
  - Chat REST API + per-user event bus + `/api/ws` (cookie + Origin checked). Background turn runner, one turn per chat.
  - Dispatcher on `sarvam-105b` (reasoning low) with 11 tools: Gmail (search, read thread, draft, send), Calendar (list, free slots, create, update, delete), ask_user, request_access. History rebuilt from the DB so approvals pause and resume the turn (D019).
  - Policy gate: the only path to tool handlers; approvals with localized one-line summaries + previews (exact draft, event + conflicts); allow_once / allow_task (task or 30-min chat grant, D020) / deny; activity_log rows. Migration `39537e2ab3d0`.
  - Untrusted wrapping for email and calendar content; language detection (script fast path + Sarvam text-lid).
  - TS types for API payloads/events + `openEvents()` helper in `apps/web/src/lib/api.ts` (no chat UI yet; that is F036).
  - Scripts: `scripts/live_chat.py` (talk to the running API as a real user over REST + WebSocket, optional auto-approve) and `scripts/seed_test_emails.py` (insert labelled test emails with Gmail `insert`, `--cleanup` trashes them).
  - Fixed: idle reaper spammed tracebacks every minute while Docker was down; now marks the computer stopped (D021).
- **Verified by:** `make test` (40 passed: policy gate, dispatcher, chat API, text helpers + existing), `make lint` clean. Live on indraneelkumar3@gmail.com: calendar question in en/hi/te/ta + romanised Hindi all correct (2-3 s); Gmail search+read in one turn; Hindi in-thread reply shown on approval card then denied; approved send to own address; create/move/delete a test event with approvals (Tamil delete); injection email ignored with no draft/approval. All test emails, drafts and events were cleaned up.
- **Next steps:**
  - F014 task worker (needed by F018), then F016 (GET /api/tasks/{id} with steps + log).
  - Day 3: F017 browser observation, F018 browser sub-agent, F019–F021. Add a `computer_start_task` tool to the dispatcher and a line in `prompts/dispatcher.md` when F018 lands.
- **Blockers / notes for next agent:**
  - Docker Desktop is not running (it quits on launch here); F008/F017+ need it. Ask the user to open it.
  - The user's real Gmail is the test account. Don't run agent checks that read personal mail; seed labelled `pocketSaathi test:` emails with `scripts/seed_test_emails.py` and scope queries to them, then `--cleanup`.
  - The user's Google Calendar timezone is UTC; tools always use `users.timezone` (Asia/Kolkata).
  - Approval summaries come from a short Sarvam call (reasoning off). Tests stub it via the autouse fixture in `tests/conftest.py`.

### 2026-12-26: Day 1 infrastructure verified
- **Agent:** Claude (Grok Build)
- **Features worked on:** F001 (complete), F003 (complete), F007 (complete), F006 (in_progress), F008 (in_progress)
- **Done:**
  - Postgres moved to Homebrew postgresql@18 + pgvector 1.0 (D017). Role/db `pocketsaathi` created; `vector` extension created as superuser.
  - Initial migration generated and applied; adds the vector extension. Upgrade/downgrade/upgrade verified.
  - `tests/test_db.py`: nearest-neighbour memory query and idempotent folder seeding.
  - Computer image built. Fixed lost cookies on stop by closing Chromium via CDP first (D018).
  - Makefile: `db` picks Homebrew or Docker; `computer-image` uses the `desktop-linux` builder when present.
- **Verified by:** 14 tests pass, ruff clean; scripted provisioner run (cold start 2.5 s, warm 2.2 s, cookie survives stop/start); noVNC page 200; Playwright via CDP; Indic fonts render; `/api/health` ok via the web proxy; Google start redirect has the right scopes and callback.
- **Next steps:** real Google sign-in and live view check, then Day 2.
- **Blockers / notes for next agent:**
  - Docker's default buildx builder on this machine is `coogee-builder` (another project, stopped). Don't change it; the Makefile passes `--builder desktop-linux`.
  - Docker SDK talks to `~/.docker/run/docker.sock` (handled in `provisioner._docker`).

### 2026-12-26: Day 1 foundations
- **Agent:** Claude (Grok Build)
- **Features worked on:** F001 (in_progress), F002 (complete), F003 (in_progress), F004 (complete), F005 (complete), F006 (in_progress), F007 (in_progress), F008 (in_progress)
- **Done:**
  - Backend scaffold (`services/api`, uv, FastAPI), config, all DB models, Alembic init, Sarvam client, Google OAuth routes, security helpers, computer provisioner + noVNC proxy.
  - Agent computer image definition (`sandbox/computer`).
  - Web scaffold (`apps/web`, Next.js 16.5): landing with Google sign-in, onboarding language picker, `/app` with computer status and live view.
  - Day-1 model validation: Sarvam 105B is viable (see `docs/SARVAM_API_NOTES.md`). Browser agent prompt saved in `services/api/app/prompts/browser_agent.md`.
- **Verified by:** `make test` (13 passed), ruff clean, `tsc` + eslint clean, live `make smoke`.
- **Next steps:** see Current status.
- **Blockers / notes for next agent:**
  - Docker Desktop quits ~4 s after launch on this machine; user must open it and clear whatever prompt it shows.
  - The Google OAuth client is reused from an older project. User must add redirect URI `http://localhost:8000/api/auth/google/callback`, enable Gmail API + Calendar API, add scopes `gmail.modify` + `calendar.events`, and add `indraneelkumar3@gmail.com` as a test user (see `docs/GOOGLE_SETUP.md`).
  - `reasoning_effort: null` does not disable Sarvam reasoning; use `"none"` (already handled in the client).
  - Next.js 16 has breaking changes vs older versions; read `apps/web/node_modules/next/dist/docs/` before writing web code (`apps/web/AGENTS.md`). `PageProps`/`LayoutProps` types come from `pnpm exec next typegen`.

### 2026-12-25: Planning and repo setup
- **Agent:** Claude (Grok Build)
- **Features worked on:** none (planning)
- **Done:**
  - Researched Instinct and Meta Muse architecture (`docs/RESEARCH_INSTINCT_MUSE.md`).
  - Verified current Sarvam API details: `sarvam-105b` tool calling and structured outputs, `saaras:v4` STT, `bulbul:v4-flash` TTS, `embeddinggemma-2` embeddings (`docs/SARVAM_API_NOTES.md`).
  - Verified Google OAuth Testing-mode limits (`docs/GOOGLE_SETUP.md`).
  - Wrote architecture, decision log, agent instructions and the full feature list (`featurelist.json`, 43 features).
  - Created public GitHub repo and pushed the first commit.
- **Verified by:** n/a (docs only)
- **Next steps:**
  - Start `F001`. Get a Sarvam API key and Google OAuth client into `.env`.
- **Blockers / notes for next agent:**
  - Need from the user: `SARVAM_API_KEY`, Google OAuth client ID/secret, and a test Gmail account for development and the demo.
