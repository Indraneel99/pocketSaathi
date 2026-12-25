# Research: how Instinct and Meta Muse work

Compiled 2026-12-25 from public sources. Used to shape pocketSaathi's design.

Sources:
- Instinct Play Store listing (2026-12-21) and https://instinct.com/
- The Verge hands-on, 2026-10-09: https://www.theverge.com/tech/1008254/instinct-agent-ai-hands-on-muse-dots
- eesel AI review: https://www.eesel.ai/blog/instinct-ai-review
- Vellum breakdown (written by a competitor, treat claims with care): https://www.vellum.ai/blog/official-instinct-breakdown
- Meta Muse launch: https://about.fb.com/news/2026/09/introducing-muse-personal-ai-agent/
- Muse safety write-up: https://muse.ai/blog/security-and-safety-for-ai-agents-our-approach-with-muse
- Muse help centre on approvals: https://www.meta.com/help/superintelligence/1385290430137537/

## Instinct

1. **Chat is the whole interface.** Text over iMessage, WhatsApp or email, or call it. A web workspace exists only for connections and settings.
2. **Connected context.** Google Workspace (Gmail, Calendar, Drive, Docs, Sheets, Tasks), plus optional contacts, location, Slack, Notion. Data is indexed, so it can find e.g. an old confirmation email to verify which doctor's office to email.
3. **Persistent cloud computer per user** with browser access and cached credentials; keeps working between messages.
4. **Top-level agent that dispatches work**, with recurring loops (follow-ups, ticket monitoring).
5. **Vault** for logins and cards: the user enters details through a secure link, never in chat. Purchases use one-time Stripe Link cards approved for a fixed amount.
6. **Proactive:** follows up on dropped threads, flags calendar conflicts, texts first.
7. **Checks before sensitive actions**, but early users reported an email sent without approval and a successful prompt injection via a malicious email.
8. **One continuous thread**, no projects or folders. Early users found it noisy.
9. Known weaknesses: captchas, 2FA walls, failures on high-demand ticket purchases, missing details hidden in pop-ups.

## Meta Muse

1. **Dedicated VM per user** ("Muse Secure VM"): an isolated Linux box with a browser, storage and compute for sub-agents and crons. The VM is the system of record for the user's data.
2. **Asynchronous:** keeps working after the app is closed, comes back when it needs approval or something changes. Not turn-by-turn: users can send follow-ups without waiting.
3. **Sentinel:** a separate agent on the same machine, isolated at the system level, is the sole permission authority for connector actions and all network egress. Muse proposes; Sentinel decides allow / deny / ask user based on user-set policy.
4. **Human-in-the-loop approvals** are shown in the client UI (not in the chat), and are strict capabilities scoped as: allow once, allow for this task, allow for this site, always allow, deny.
5. **Read vs write permissions** per connector (e.g. read mail only vs also send).
6. **Credentials are hidden from the agent:** stored in secure storage and used without the model seeing them.
7. **Audit trail** of everything done and planned.
8. **Memory** of what matters, with the ability to tell it to forget things.

## What pocketSaathi borrows and simplifies

| Instinct / Muse | pocketSaathi |
|---|---|
| Messaging channels | Messaging-style web app with voice notes |
| Workspace indexing | Gmail + Calendar indexing at onboarding, then incremental |
| Persistent cloud computer | Per-user Docker container (Chromium + noVNC), persistent profile volume |
| Dispatcher + recurring loops | Dispatcher agent + background task worker + scheduler |
| Vault | User logs in via take-over; we store no site passwords |
| Stripe Link one-time cards | Stop before payment, user completes it |
| Sentinel + scoped approvals | Code-based policy gate with allow once / allow for this task / deny |
| Single thread (Instinct) | Memory folders with auto-filing (our differentiator) |
| Audit trail | Activity log per task |
| Frontier proprietary models | Sarvam 105B + Sarvam speech and embeddings, 4 Indian languages |
