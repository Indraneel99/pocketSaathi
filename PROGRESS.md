# Progress

Running log of work on pocketSaathi. Newest session at the top. Every agent session must add an entry before ending (see `AGENTS.md`).

## Current status

- **Phase:** Day 1 nearly done. F001–F005 and F007 complete. F006 and F008 are verified except for a real Google sign-in and the live view through the API proxy.
- **Next steps:** sign in at http://localhost:3000 with the test user, check `/api/me`, the container starting, and the live view on `/app`. Then Day 2 (F009+).
- **Hackathon timeline:** 5 days. Day plan is in `docs/ARCHITECTURE.md` section 11 and in each feature's `day` field.
- **Known risks:**
  - Sarvam 105B reliability on multi-step browser control. Mitigation: text-based page observation, step limits, stop-and-ask behaviour, Gmail/Calendar via APIs not the browser. Validate on Day 1 (`F005`).
  - Google OAuth in Testing mode: test users must be added manually, and consent expires after 7 days. Re-login before the demo.
  - Bot detection / captchas on popular sites. Demo tasks should use sites that work, with take-over for logins.

## Session log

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
