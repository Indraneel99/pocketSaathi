# Deploy pocketSaathi for judging

Run the whole stack on one Linux VM with Docker and HTTPS (F042). Local development still uses `make db`, `make api` and `make web`.

## Current judging host (2026-12-28)

- GCP project: `pocketsaathi-518914` (pocketSaathi)
- VM: `pocketsaathi` in `asia-southeast1-b`, `e2-standard-2` (2 vCPU, 8 GB), static IP `35.187.241.106`
- Public URL: https://35-187-241-106.sslip.io
- This project had no registered domain, so the hostname is the VM IP on sslip.io. Caddy obtained a Let's Encrypt certificate for that name.

Google sign-in on this URL uses these OAuth values on the client in the same project:
- Authorised JavaScript origin: `https://35-187-241-106.sslip.io`
- Authorised redirect URI: `https://35-187-241-106.sslip.io/api/auth/google/callback`

Verified 2026-12-28: a test user signed in and ran a browser demo on this URL.

## What you need

- A VM with Docker Engine and the Compose plugin. `e2-standard-2` (2 vCPU, 8 GB) is enough for a few users, because each computer is limited to 1 CPU and 2 GB and starts only when a task needs it.
- A DNS name pointing at the VM (`A` / `AAAA` record).
- Ports **80** and **443** open to the internet. Leave SSH open for yourself. Do **not** open Postgres, the API, Next.js, CDP or noVNC ports.
- The same `.env` secrets as local development (`SARVAM_API_KEY`, Google client, `SESSION_SECRET`, `TOKEN_ENCRYPTION_KEY`).
- Google OAuth updated for the public origin (below).

Computer containers publish CDP and noVNC on the VM so the API container can reach them (`COMPUTER_PUBLISH_HOST=0.0.0.0`, D039). The cloud firewall is what keeps those ports private.

## Google OAuth

In the Google Cloud OAuth client (see [`GOOGLE_SETUP.md`](GOOGLE_SETUP.md)):

1. Authorised JavaScript origin: `https://YOUR_DOMAIN`
2. Authorised redirect URI: `https://YOUR_DOMAIN/api/auth/google/callback`
3. Keep the localhost values if you still develop locally.
4. Add every judge who will sign in as a **test user**. Testing-mode consent expires after 7 days; sign in again before judging.

## Configure the VM

```bash
git clone <this-repo> pocketsaathi
cd pocketsaathi
cp .env.example .env
# Fill SARVAM_API_KEY, Google credentials, SESSION_SECRET, TOKEN_ENCRYPTION_KEY.
# Then set the public origin (no trailing slash):
#   PUBLIC_ORIGIN=https://YOUR_DOMAIN
#   CADDY_SITE_ADDRESS=YOUR_DOMAIN
#   POSTGRES_PASSWORD=<long random password>
```

`PUBLIC_ORIGIN` must be `https://YOUR_DOMAIN`. Caddy obtains a Let's Encrypt certificate for `CADDY_SITE_ADDRESS`.

## Start

```bash
docker compose -f docker-compose.prod.yml --profile build build computer-image
docker compose -f docker-compose.prod.yml --env-file .env up -d --build
```

On this Mac, Docker Desktop's default builder can hang; `make prod-up` uses the `desktop-linux` builder when it is present (same as `make computer-image`).

The API container runs `alembic upgrade head` on start, mounts the Docker socket, and creates one computer container per signed-in user.

Check:

```bash
curl -fsS https://YOUR_DOMAIN/api/health
# {"status":"ok","db":"ok"}
```

Open `https://YOUR_DOMAIN`, sign in with a test user, and run a scenario from [`DEMO_SCRIPT.md`](DEMO_SCRIPT.md).

## Local smoke test (HTTP, no public DNS)

On a machine with Docker, after filling `.env`:

```bash
PUBLIC_ORIGIN=http://localhost CADDY_SITE_ADDRESS=:80 \
  docker compose -f docker-compose.prod.yml --env-file .env build --builder desktop-linux
PUBLIC_ORIGIN=http://localhost CADDY_SITE_ADDRESS=:80 \
  docker compose -f docker-compose.prod.yml --env-file .env up -d
curl -fsS http://localhost/api/health
```

Google sign-in on this HTTP origin only works if both of these are registered on the OAuth client:
- Authorised JavaScript origin: `http://localhost`
- Authorised redirect URI: `http://localhost/api/auth/google/callback`

`http://localhost:8000/api/auth/google/callback` is the local `make api` URI and does not cover the production stack on port 80. Prefer the real HTTPS deploy for judging.

## Updates and logs

```bash
git pull
docker compose -f docker-compose.prod.yml --profile build build computer-image
docker compose -f docker-compose.prod.yml --env-file .env up -d --build
docker compose -f docker-compose.prod.yml logs -f api
```

A rebuilt computer image is applied the next time that user's computer starts (D022). Profile volumes keep site logins.

## Stop

```bash
docker compose -f docker-compose.prod.yml down
```

Add `-v` only if you intend to wipe the database, media and Caddy certificates.
