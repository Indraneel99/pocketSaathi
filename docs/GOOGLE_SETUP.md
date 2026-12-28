# Google OAuth setup (Gmail + Calendar)

Verified against Google's docs on 2026-12-25:
- https://support.google.com/cloud/answer/15549945 (app audience, Testing mode, Personal mode)
- https://developers.google.com/identity/protocols/oauth2 (refresh token expiry)

## Scopes

| Scope | Why | Classification |
|---|---|---|
| `openid`, `email`, `profile` | Sign-in | basic |
| `https://www.googleapis.com/auth/gmail.modify` | Read mail, create drafts, send, label | **restricted** |
| `https://www.googleapis.com/auth/calendar.events` | Read and write events on the user's calendars | sensitive |

Request offline access (`access_type=offline`, `prompt=consent`) to get a refresh token.

## Limits that matter for the hackathon

- **Testing mode (External user type):** max **100 test users**, each must be added manually on the OAuth consent screen. Users see an "unverified app" warning. **Authorisations and refresh tokens expire 7 days after consent.** Re-login right before the demo and judging.
- **Production mode with restricted Gmail scopes** requires Google verification plus a yearly CASA security assessment. Not feasible for the hackathon.
- **Personal mode** (single Google account that created the project) has no 7-day expiry and no verification, but only that one account can sign in. Useful for the developer's own testing account.
- The code must handle `invalid_grant` on refresh by marking the connection as expired and asking the user to sign in again.

## Steps

1. Create a project at https://console.cloud.google.com/.
2. Enable **Gmail API** and **Google Calendar API** (APIs & Services → Library).
3. Configure the OAuth consent screen (Google Auth Platform → Branding / Audience / Data access):
   - User type: **External**, publishing status: **Testing**.
   - App name: pocketSaathi. Support email: yours.
   - Add the scopes listed above under Data access.
   - Add test users: your own Gmail, a dedicated demo Gmail account, and any judges' emails if they need to sign in.
4. Create credentials → OAuth client ID → **Web application**:
   - Authorised JavaScript origin: `http://localhost:3000`
   - Authorised redirect URI: `http://localhost:8000/api/auth/google/callback`
   - For the local production stack on port 80, also add origin `http://localhost` and redirect URI `http://localhost/api/auth/google/callback`.
   - When deploying (F042), also add origin `https://YOUR_DOMAIN` and redirect URI `https://YOUR_DOMAIN/api/auth/google/callback`. See [`DEPLOY.md`](DEPLOY.md).
   - Current judging host: origin `https://35-187-241-106.sslip.io` and redirect URI `https://35-187-241-106.sslip.io/api/auth/google/callback`.
5. Put the client ID and secret in `.env` (`GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI`).

## Demo account tip

Use a dedicated Gmail account for the demo and seed it with realistic emails (an interview invite, a train ticket confirmation, a meeting request from a colleague, a bill) and a few calendar events. See feature `F040`.
