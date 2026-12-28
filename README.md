# pocketSaathi

**A personal AI assistant that does the work, in your language.**

pocketSaathi is a mini, open version of personal agents like Instinct and Meta Muse, built on Sarvam AI for the Sarvam Year-End Hackathon. Sign in with Google, and pocketSaathi reads your Gmail and Calendar, spins up a dedicated cloud computer just for you, and completes tasks on your behalf (replying to emails, scheduling, filling forms) while you talk to it in **English, Hindi, Telugu or Tamil**, by text or voice.

- **Live app:** https://35-187-241-106.sslip.io
- **Backup demo video:** [`docs/demo/pocketsaathi-demo.mp4`](docs/demo/pocketsaathi-demo.mp4)
- **Source:** https://github.com/Indraneel99/pocketSaathi
- **Judging script:** [`docs/DEMO_SCRIPT.md`](docs/DEMO_SCRIPT.md)

> Status: demo-ready. See [`PROGRESS.md`](PROGRESS.md) and [`featurelist.json`](featurelist.json). Deploy steps are in [`docs/DEPLOY.md`](docs/DEPLOY.md). Submission notes are in [`docs/SUBMISSION.md`](docs/SUBMISSION.md).

## Screenshots

| Landing | Signed-in app |
|---|---|
| ![Landing page with taglines in four languages](docs/screenshots/landing.png) | ![Three-pane app with folders, chat and live computer](docs/screenshots/app.png) |

| Demo mail summary | Approval before send |
|---|---|
| ![Scoped demo-mail summary](docs/screenshots/mail-summary.png) | ![Approval card showing the exact email draft](docs/screenshots/approval.png) |

| Live computer task | Memory folders |
|---|---|
| ![Tamil browser task with titles, prices and step log](docs/screenshots/computer-task.png) | ![Jobs folder memories with edit and forget](docs/screenshots/memories.png) |

![Sarvam pipeline demo: language ID, embeddings, 105B plan and reply, Bulbul TTS](docs/screenshots/sarvam-demo.png)

## What it does

- **Connects your context.** Google sign-in grants Gmail and Calendar access. On first login it indexes recent mail and upcoming events so it already knows your schedule, contacts and open threads.
- **Has its own computer.** Every user gets a dedicated containerised computer with a real Chromium browser. You can watch it work live and take over at any time (e.g. to log in to a site).
- **Does any task, not a fixed list.** A Sarvam 105B agent plans and uses tools: Gmail, Calendar, the browser, and memory. When it cannot proceed (login wall, captcha, OTP, payment, missing permission), it stops and tells you exactly what it needs.
- **Asks before acting.** Reading is free; every write action (send email, create event, submit form, purchase) pauses for your approval, enforced in code, not by the model.
- **Remembers, in folders.** Every chat is automatically filed into a memory folder (Jobs, Travel, Finance, ...). Facts learned are stored per folder, retrieved when relevant, and fully visible, editable and deletable.
- **Proactive.** Watches your inbox for things that need action, sends a morning briefing, flags calendar conflicts.
- **Speaks your language.** Voice notes in, spoken replies out, in 4 languages, with code-mixed speech (Hinglish, Tanglish) supported.

## Built with Sarvam

| Need | Sarvam product | Model ID |
|---|---|---|
| Agent brain, tool calling, planning | Sarvam 105B (Chat Completions v2) | `sarvam-105b` |
| Voice notes to text (auto language detect) | Saaras v4 speech-to-text | `saaras:v4` |
| Spoken replies | Bulbul v4 Flash text-to-speech | `bulbul:v4-flash` |
| Memory search vectors | Embeddings API | `embeddinggemma-2` |
| Language identification | Text LID | `text-lid` |

`/demo` runs one typed or spoken request through that pipeline and shows each model, latency and output. Nothing on that page is executed against Gmail, Calendar or the computer.

## Architecture at a glance

```mermaid
flowchart LR
    Web["Web app (Next.js)"] <--> API["Backend (FastAPI)"]
    API <--> Sarvam["Sarvam APIs"]
    API <--> Google["Gmail + Calendar APIs"]
    API <--> Computer["Per-user computer (Docker: Chromium + noVNC)"]
    API <--> DB[("Postgres + pgvector")]
    Computer -. live view .-> Web
```

Full design: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Repository layout

```
apps/web/            Next.js frontend (chat, folders, live computer view, approvals)
services/api/        FastAPI backend (agent, tools, policy gate, memory, worker)
sandbox/computer/    Docker image for the per-user agent computer
docs/                Architecture, decisions, API notes, setup guides, demo video
featurelist.json     Source of truth for features and their status
PROGRESS.md          Session-by-session progress log
AGENTS.md            Instructions for coding agents working on this repo
```

## Getting started

Prerequisites:

- Docker Desktop (running)
- Python 3.12+ with [`uv`](https://docs.astral.sh/uv/)
- Node.js 20+ with `pnpm`
- A Sarvam API key ([dashboard](https://dashboard.sarvam.ai))
- A Google Cloud project with an OAuth client. See [`docs/GOOGLE_SETUP.md`](docs/GOOGLE_SETUP.md).

```bash
cp .env.example .env            # fill in keys; generate SESSION_SECRET and TOKEN_ENCRYPTION_KEY as noted inside
cd services/api && uv sync && cd ../..
cd apps/web && pnpm install && cd ../..

make db                         # Postgres + pgvector (brew install postgresql@18 pgvector, or Docker)
make migrate                    # create tables
make computer-image             # build the per-user agent computer image
make api                        # backend on http://localhost:8000
make web                        # frontend on http://localhost:3000
```

Other commands: `make test` (uses a separate `pocketsaathi_test` database), `make lint`, `make smoke` (live Sarvam model checks). Production on one VM: `make prod-up` (see [`docs/DEPLOY.md`](docs/DEPLOY.md)).

To rehearse the judging script, seed labelled demo mail and run [`docs/DEMO_SCRIPT.md`](docs/DEMO_SCRIPT.md).

## Known limitations

- The browser agent is text-only. Canvas UIs, awkward date pickers (IRCTC / erail) and some bot walls need take-over.
- Google OAuth stays in Testing mode. Test users must be added by hand, and consent expires after 7 days.
- The public host is `sslip.io`, so Google's consent screen names that host.
- Payments are out of scope. The agent stops on a payment page and hands over.
- Development used a personal Gmail inbox. Demo mail is labelled `pocketSaathi demo:` so it can be cleaned up.

## Docs

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md): system design
- [`docs/DECISIONS.md`](docs/DECISIONS.md): decision log
- [`docs/SARVAM_API_NOTES.md`](docs/SARVAM_API_NOTES.md): verified Sarvam API facts
- [`docs/GOOGLE_SETUP.md`](docs/GOOGLE_SETUP.md): Google OAuth setup and limits
- [`docs/DEPLOY.md`](docs/DEPLOY.md): single-VM HTTPS deploy for judging
- [`docs/DEMO_SCRIPT.md`](docs/DEMO_SCRIPT.md): judging prompts, sites and fallbacks
- [`docs/SUBMISSION.md`](docs/SUBMISSION.md): hackathon submission copy
- [`docs/RESEARCH_INSTINCT_MUSE.md`](docs/RESEARCH_INSTINCT_MUSE.md): how Instinct and Muse work, and what we borrow

## License

MIT
