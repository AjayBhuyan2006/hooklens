# HookLens – Webhook Inspector & Relay Platform

HookLens gives you a public URL that catches any HTTP request, stores it exactly as it arrived, shows it in a dashboard
and can forward it (relay) to another service with automatic retries. You can search, analyse, replay and export what
was received.

- **Detailed reference** (every API, every setting, phase by phase): [docs/REFERENCE.md](docs/REFERENCE.md)
- **Deployment guide** (server, HTTPS, backups): [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)

## Contents

1. [Features](#1-features) · 2. [Tech stack](#2-tech-stack) · 3. [Architecture](#3-architecture) · 4. [Folder structure](#4-folder-structure) · 5. [Database design](#5-database-design) · 6. [Installation and local development](#6-installation-and-local-development-windows-powershell) · 7. [Environment variables](#7-environment-variables) · 8. [Docker](#8-docker) · 9. [API documentation](#9-api-documentation) · 10. [Authentication](#10-authentication) · 11. [Testing webhooks](#11-testing-webhooks) · 12. [Relay](#12-relay) · 13. [Replay](#13-replay) · 14. [Worker and retries](#14-worker-and-retries) · 15. [HMAC signatures](#15-hmac-signatures) · 16. [SSRF protection](#16-ssrf-protection) · 17. [Testing the project](#17-testing-the-project) · 18. [CI](#18-continuous-integration) · 19. [Deployment](#19-deployment) · 20. [Production readiness](#20-production-readiness) · 21. [Known limitations](#21-known-limitations) · 22. [Future improvements](#22-future-improvements)

## Screenshots

### Dashboard
![Dashboard with request totals, delivery success rate and charts](docs/screenshots/dashboard.png)

### A hook with its captured requests
![A hook showing captured requests and their relay status](docs/screenshots/hook-detail.png)

### Inspect every captured request
![A captured webhook with its headers and JSON body, and a Replay button](docs/screenshots/request-inspector.png)

### Copy any request as a cURL command
![Copy a captured request as a cURL command for PowerShell or bash](docs/screenshots/curl-export.png)

### Relay deliveries, retries and replay
![Delivery attempts with delivered and failed relays, retries and replay](docs/screenshots/deliveries.png)

### Search and filter captured requests
![Searching and filtering captured requests](docs/screenshots/search-analytics.png)

## 1. Features

- Catch every HTTP method on `/hook/<token>`: raw body (any content type, binary safe), headers, query parameters, sender IP, timing.
- Sensitive headers (Authorization, cookies, API keys) are redacted in storage.
- Accounts: email + password (Argon2), email verification with a 4-digit code, optional Google sign-in, server-side sessions with sliding expiry.
- Hook management: create, edit, activate/deactivate, delete, per-hook signing secret.
- Relay: forward each request to a destination URL, with a durable job queue, retries with exponential backoff and jitter, crash recovery.
- Delivery history: every attempt is recorded (status code, reply preview, duration, error).
- Replay: send a stored request again (manual, with preview, idempotency headers).
- Search and filters (method, path, event name, IP, delivery status, destination status, dates), analytics charts, cURL export.
- Retention: automatic cleanup of old captures (per user, optional).
- Security: HMAC signature check, SSRF-safe delivery, rate limits (shared in PostgreSQL), CSRF header, strict security headers, request size limits, ownership checks on every object.
- Operations: `/health` (liveness), `/ready` (database + migrations), structured JSON logs with request/delivery ids, graceful worker shutdown.

## 2. Tech stack

| Part | Technology |
|---|---|
| API | Python 3.11+, FastAPI, SQLModel/SQLAlchemy 2, Alembic, psycopg 3, pydantic-settings, httpx |
| Auth/crypto | argon2-cffi, PyJWT, cryptography (Fernet for stored secrets) |
| Database | PostgreSQL 16 |
| Worker | Same code base, `python -m app.worker` (database-backed queue, no Redis needed) |
| Dashboard | React 19, Vite, Tailwind CSS 4, React Router, Axios, Recharts |
| Tests | pytest (backend), Vitest + React Testing Library (frontend), Playwright (browser E2E) |
| Delivery | Docker (multi-stage images), Docker Compose, Caddy (HTTPS), GitHub Actions |

## 3. Architecture

```text
 Webhook provider ──HTTPS──┐
                           ▼
 Browser ──HTTPS──►  Reverse proxy (Caddy: TLS, routing, body limit)
                      │ /api /hook /health /ready          │ everything else
                      ▼                                    ▼
                 FastAPI API  ◄───────────────────  Dashboard (nginx, static React)
                      │  saves capture + delivery job (one transaction)
                      ▼
                 PostgreSQL  ◄──── claims jobs (FOR UPDATE SKIP LOCKED) ──── Worker(s)
                                                                               │ SSRF-safe HTTPS/HTTP
                                                                               ▼
                                                                      Destination service
```

Why it is built this way:

- **The database is the queue.** A capture and its delivery job are saved in one transaction, so a webhook is never accepted without a job, and a worker crash loses nothing. Workers claim jobs with `FOR UPDATE SKIP LOCKED`, so several workers never take the same job. A silent worker's lease expires and another worker takes over.
- **The API never calls destinations.** Slow or hostile destinations cannot slow down webhook intake; only workers talk to them.
- **One image, three commands** (API, worker, one-off migration) keeps versions in step.
- **Migrations are a separate step**, not run by each replica at start-up. The API checks (`/ready`) that the schema is current.

## 4. Folder structure

```text
app/                 backend
  core/              settings, middleware, logging, readiness, error handlers
  database/          engine and sessions
  models/            SQLModel tables
  repositories/      SQL queries
  routers/           HTTP endpoints (auth, hooks, captures, jobs, analytics, retention, webhook, health)
  schemas/           request/response models
  services/          business logic (delivery, retry, SSRF, signatures, sessions, analytics, ...)
  worker.py          the delivery worker
alembic/             migrations
tests/               backend tests (pytest, real PostgreSQL test database)
frontend/            React dashboard (src/, nginx/, Dockerfile)
e2e/                 Playwright end-to-end script
docs/                REFERENCE.md, DEPLOYMENT.md
.github/workflows/   CI
Dockerfile           backend image          docker-compose.yml        development stack
docker-compose.prod.yml  production stack   Caddyfile                 production proxy
requirements.txt     runtime dependencies   requirements-dev.txt      tests, lint, audit
.env.example         local settings         .env.production.example   production settings
```

## 5. Database design

| Table | Purpose | Key columns |
|---|---|---|
| `users` | accounts | email (unique), password hash, `email_verified`, `is_active` |
| `auth_sessions` | server-side logins | user, token hash, idle/absolute expiry |
| `email_verification_tokens` | 4-digit email codes | user, keyed hash of the code, expiry, wrong-guess counter, used time |
| `password_reset_codes` | 6-digit "forgot password" codes | user, keyed hash of the code, expiry, guess counter, used time |
| `hooks` | one webhook URL | token (unique), name, `relay_url`, `is_active`, encrypted signing secret, `user_id` |
| `captures` | every received request | `hook_id` (FK, cascade), method, path, headers/query (JSONB), raw body (bytea), size, IP, `received_at` |
| `delivery_jobs` | the queue | `capture_id` (FK), `delivery_id` (UUID), type (relay/replay), status, attempts, `next_attempt_at`, lock owner/time |
| `delivery_attempts` | history of every try | job, capture, attempt number, status code, reply preview, error, timings |
| `rate_limit_counters` | shared rate-limit windows | key, window, count |
| `retention_runs` | cleanup log | run id, counts |

Deleting a hook deletes its captures, jobs and attempts (`ON DELETE CASCADE`). Every query that returns a user's data
filters by `user_id`; the tests check that another user gets 404 for each object. Schema changes are Alembic migrations
in `alembic/versions` (latest: `c7e1a4d90b52`).

## 6. Installation and local development (Windows PowerShell)

Needs Python 3.11+, Node 20.19+/22, Docker Desktop (for PostgreSQL).

```powershell
cd D:\Projects\hooklens
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # if blocked: Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
pip install -r requirements-dev.txt   # runtime + tests + lint tools
Copy-Item .env.example .env           # then edit .env (next section)
docker compose up -d db               # PostgreSQL only
alembic upgrade head                  # create/update tables (repeat after every update)

# window 1: API            window 2: worker            window 3: dashboard
uvicorn app.main:app --reload         python -m app.worker        cd frontend; npm install; npm run dev
```

Open the dashboard at http://localhost:5173 and the API reference at http://localhost:8000/docs.
With `EMAIL_BACKEND=console` (the default) **no real email is sent**: the email, including the 4-digit code, is printed in the API window
(`docker compose logs api` with Docker). To receive real email see [Email verification](#email-verification-and-real-email) below.

## 7. Environment variables

Copy `.env.example` (local) or `.env.production.example` (server). Every variable is explained there; the important ones:

| Variable | Meaning |
|---|---|
| `APP_ENV` | `development` (default), `test`, `production`. **`production` makes the app refuse unsafe values** and list every problem at start-up. |
| `POSTGRES_USER/PASSWORD/DB/HOST/PORT` | database. In production the password must be 12+ characters and not a placeholder. |
| `AUTH_SECRET_KEY` | required, 32+ random characters |
| `RELAY_SECRET_KEY` | Fernet key that encrypts stored signing secrets and forwarded headers. Back it up; losing it makes those values unreadable. |
| `PUBLIC_BASE_URL`, `FRONTEND_BASE_URL`, `CORS_ORIGINS` | public addresses; `https` in production |
| `AUTH_COOKIE_SECURE`, `ENABLE_HSTS`, `TRUSTED_PROXY_HOPS` | HTTPS cookie flags; number of proxies in front of the API |
| `RELAY_ALLOW_PRIVATE_DESTINATIONS` | switches SSRF protection off; forbidden in production |
| `EMAIL_BACKEND` + `SMTP_*` | `console` for development, `smtp` required in production |
| `LOG_LEVEL`, `LOG_FORMAT` | `INFO`/`DEBUG`..., `text` or `json` |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, ... | connection pool per process |
| `DELIVERY_*`, `RETENTION_*`, `RATE_LIMIT_*`, `MAX_BODY_BYTES` | behaviour and limits |

**Generating secrets** (do it on your own machine or the server; never paste real secrets in chats or commit them):

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"                           # AUTH_SECRET_KEY, database password
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"   # RELAY_SECRET_KEY
```

`.env`, `.env.*` (except the two `.example` files), keys and dumps are in `.gitignore` and `.dockerignore`.

## 8. Docker

Development stack (database, one-off migration, API, worker, dashboard):

```powershell
Copy-Item .env.example .env       # set POSTGRES_PASSWORD, AUTH_SECRET_KEY
docker compose up -d --build
# dashboard http://localhost:5173   API http://localhost:8000   health: curl http://localhost:8000/ready
docker compose logs -f api worker
docker compose up -d --scale worker=3      # more workers
docker compose down                        # stop (data stays in the volume); add -v to delete data
```

Images: the backend image is multi-stage (dependencies in a builder stage, no pip cache, **no test tools**), runs as a
non-root user, has a `HEALTHCHECK`, and shuts down gracefully. The dashboard image builds with Node and is served by
`nginx-unprivileged` (non-root, port 8080). The worker is the backend image with another command and a heartbeat
healthcheck. Migrations run in the separate `migrate` service (once per `up`), never inside API/worker replicas.
Production stack: see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## 9. API documentation

Interactive docs (Swagger UI) are at `/docs` in development. In production they are off unless `DOCS_ENABLED=true`.
The full endpoint list with examples is in [docs/REFERENCE.md](docs/REFERENCE.md). Health endpoints:
`GET /health` (process is up, no database) and `GET /ready` (database reachable and migrations current; 503 otherwise, without details).
Every response has an `X-Request-ID` header; send your own (8–64 safe characters) to correlate logs.

## 10. Authentication

Register on the dashboard, confirm the email link, sign in. The session is an HttpOnly cookie (`__Host-` prefixed over
HTTPS, SameSite=Lax) backed by a server-side session; mutating `/api` calls need the `X-Requested-By` header (CSRF defence).
From scripts use the same cookie, e.g. with `curl -c jar -b jar`. Google sign-in is optional (`GOOGLE_CLIENT_ID/SECRET`).
Details and rate limits: [docs/REFERENCE.md](docs/REFERENCE.md) (Phase 8 and 9).

### Email verification and real email

After registering, HookLens emails a **4-digit code** ("Your verification code is: 4821") and asks for it on the next page.
The right code confirms the address **and signs the person in**, so they land on the dashboard without typing the password again.
Until then the account cannot sign in. Google sign-in needs no code: Google has already verified the address.
The code works once, expires after `EMAIL_CODE_MINUTES` (10), and allows `EMAIL_CODE_MAX_ATTEMPTS` (5) wrong guesses, after which it is
destroyed and a new one must be requested (at most one per minute and three per hour per address). Only 10,000 codes exist, so these limits,
not secrecy, are the protection: a stranger has roughly a 5-in-10,000 chance per code. The code is stored only as a keyed hash.

### Forgot password

On the sign-in page, **Forgot password?** asks for the account email. HookLens emails a **6-digit code** ("Your password reset code is: 482913");
the next page takes the code plus a new password. A correct code sets the password, **signs out every other login of that account**,
and signs the person in, so they land on the dashboard.

- The page and the API answer **the same way whether or not the email has an account**, so nobody can use the form to find out who is registered.
  (The code only arrives if there is an account; look in the inbox and spam folder.)
- Six digits, not four: a stolen reset takes over a whole account. Same guards as the sign-up code: 10 minutes, one use, 5 wrong guesses
  destroy the code (`PASSWORD_RESET_MINUTES`, `PASSWORD_RESET_MAX_ATTEMPTS`), and rate limits (one code a minute and three an hour per address).
- Accounts that only use Google sign-in have no password, so no code is sent for them.
- Resetting also confirms the email address (the person just proved they can read that mailbox), so an account that never finished sign-up can be rescued this way.

**Why you may not receive email:** with `EMAIL_BACKEND=console` the message is only printed in the API's log. To send real email use SMTP.
Example with a Gmail account (fine for development and small projects, not for large volumes):

1. Turn on 2-Step Verification for the Google account, then create an **App password** (Google Account → Security → 2-Step Verification → App passwords). It is a 16-character password made only for this app.
2. Put this in `.env` (never commit it), then restart the API (`docker compose up -d` or restart `uvicorn`):

```text
EMAIL_BACKEND=smtp
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_STARTTLS=true
SMTP_USERNAME=your.address@gmail.com
SMTP_PASSWORD=<the 16-character app password>
EMAIL_FROM=HookLens <your.address@gmail.com>
```

3. Register again. If nothing arrives, check the spam folder and the API log: a failed send logs "Could not send email" with the error type (never the address or the code).
For a real deployment use a transactional email service (Brevo, Mailgun, SendGrid, Amazon SES, ...) with its SMTP settings and a sender address on your own domain.

## 11. Testing webhooks

Create a hook in the dashboard and send to its URL:

```powershell
Invoke-RestMethod -Method Post -Uri "http://localhost:8000/hook/<token>?source=test" -ContentType "application/json" -Body '{"event":"paid"}'
```

**Receiving webhooks from the internet while developing** (Stripe, GitHub, ...): use a secure tunnel and never open router ports.

```powershell
cloudflared tunnel --url http://localhost:8000        # prints https://<random>.trycloudflare.com
# or: ngrok http 8000
```

Then set `PUBLIC_BASE_URL` in `.env` to the tunnel address, restart the API, and use the hook URL
`https://<random>.trycloudflare.com/hook/<token>` at the provider. The tunnel exposes only the port you give it, the tunnel
address is public (anyone who knows a hook token can post to it), so use signature checking for anything sensitive,
and stop the tunnel when finished. Both tools need their own (free) account/installation; this project does not include them.

## 12. Relay

Set a destination URL on a hook. The worker forwards the request (method, body, safe headers; `Host` and hop-by-hop headers dropped;
secret headers are forwarded only if `RELAY_SECRET_KEY` is set) and adds `X-HookLens-Event-Id`, `-Delivery-Id`, `-Attempt`.
Redirects are not followed. Details: [docs/REFERENCE.md](docs/REFERENCE.md) (Phase 5).

## 13. Replay

On a capture page choose **Replay**, review the preview (destination, method, headers you may override), confirm.
A replay is a new job with a new delivery id and the same event id, so receivers can deduplicate. Rate limited per user.

## 14. Worker and retries

`python -m app.worker` polls for due jobs. Failures that can succeed later (network errors, timeouts, 408, 429, 5xx) are
retried with exponential backoff and jitter (`DELIVERY_MAX_ATTEMPTS`, `DELIVERY_INITIAL_DELAY`, `DELIVERY_MAX_DELAY`);
other 4xx are final. A job locked by a worker that died is taken over after `DELIVERY_JOB_LOCK_TIMEOUT`. On SIGTERM/SIGINT the worker
finishes the delivery in progress and stops (a second signal forces exit); an unexpected error in the loop is logged and the worker keeps running.
Delivery is **at least once**: a crash after the destination answered but before it was saved can cause a repeat, which is why the event id header exists.

## 15. HMAC signatures

A hook can require `X-HookLens-Signature: sha256=<hex HMAC-SHA256 of the raw body>` computed with the hook's signing secret
(shown once, stored encrypted). Comparison is constant-time; unsigned or wrongly signed requests get 401 and are not stored. This is
HookLens's own format, not Stripe's or GitHub's. Example code: [docs/REFERENCE.md](docs/REFERENCE.md) (Phase 8).

## 16. SSRF protection

Relay destinations are validated when saved **and** again when the worker connects: scheme http/https only, every DNS answer
must be a public address (loopback, private, link-local, metadata, multicast, reserved ranges are refused), the connection goes to the validated IP
(defeats DNS rebinding), redirects are not followed, timeouts and response-size caps apply. `RELAY_ALLOW_PRIVATE_DESTINATIONS=true` disables this
and is refused in production. This is strong basic protection, not a formal guarantee: put the worker in a network that cannot reach your internal systems as a second layer.

## 17. Testing the project

```powershell
# backend (needs PostgreSQL running; tests use their own database "<POSTGRES_DB>_test" and never touch your data)
pytest -q
ruff check .                      # code quality (imports, unused code, likely bugs)
# frontend
cd frontend; npm test; npm run lint; npm run build
# browser end-to-end (needs the running stack): see e2e/README.md
```

Backend tests cover registration/login, authentication and authorization (ownership), hook management, capture of all methods, raw bodies,
headers/query, relay with mocked destinations, delivery attempts, replay, the persistent worker, retries, crash recovery, HMAC, SSRF, rate limits,
search, analytics, retention, migrations, production configuration, readiness, request ids and log safety. Frontend tests cover login, registration,
protected routes, the app shell and mobile menu, hooks (create/edit/delete), request list and inspector, replay, delivery history, search/filters,
analytics, error and loading states. No test contacts a real external service.

## 18. Continuous integration

`.github/workflows/ci.yml` runs on every push and pull request: backend (PostgreSQL service, ruff, pytest), frontend (lint, tests, build),
Docker (builds both images, checks the image is non-root and without pytest, checks unsafe production config is refused, validates both Compose files, starts the
dev stack and probes `/ready`), and a dependency audit (`pip-audit`, `npm audit`; informational, does not block). A failing required job fails the run.
The workflow uses no secrets (throw-away test values only). If you later add deployment, store credentials under
**GitHub → Settings → Secrets and variables → Actions** and reference them as `${{ secrets.NAME }}`; never write them in the YAML.

## 19. Deployment

Summary (full guide in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)): one Linux server with Docker, `docker-compose.prod.yml`
(Caddy for HTTPS, API, worker, dashboard, PostgreSQL on a private network with a persistent volume), a domain name, an SMTP account.
**Nothing has been deployed by this project**; the guide is a prepared procedure you run yourself.

## 20. Production readiness

Implemented: debug off, docs off by default, strict configuration validation, CORS limited to listed https origins, secure cookies/HSTS,
request body limits (app and proxy), rate limiting, SSRF protection, encrypted secrets, connection pool with pre-ping and timeouts,
liveness and readiness endpoints, structured logs (`LOG_FORMAT=json`) with request id, worker id, job id, delivery id, capture id; webhook tokens are masked in
access logs and passwords, tokens, signing secrets and bodies are never logged; exceptions are logged as class and location only; graceful shutdown; non-root, read-only-friendly containers;
no published database port in production; pinned dependencies, audited with `pip-audit` / `npm audit`.

## 21. Known limitations

- Delivery is at-least-once, not exactly-once.
- One PostgreSQL instance is a single point of failure; backups are your responsibility (see the deployment guide). No built-in high availability.
- Caddy/nginx access logs contain webhook tokens in URLs (the app's own logs mask them). Keep proxy logs short-lived.
- HMAC uses HookLens's own header format only.
- Login/registration rate limits are per client address (users behind one NAT share a bucket); webhook limits are per hook. Counters are shared through PostgreSQL.
- Captured bodies are stored in PostgreSQL (up to `MAX_BODY_BYTES`, 1 MiB default); heavy traffic needs retention enabled and database sizing.
- Email deliverability checks and Google sign-in need outbound internet access.
- Docker image builds, Compose start-up and the production stack were **not executed in the environment where this phase was written** (see section 17 and the final report); CI performs them on GitHub.
- The SSRF defence assumes a normal resolver; defence in depth (egress firewall for the worker) is recommended.

## 22. Future improvements

Provider-compatible signature schemes (Stripe/GitHub), per-hook response customisation, teams/shared hooks, WebSocket live view,
exactly-once helpers, object storage for large bodies, metrics endpoint (Prometheus) and alerts, partitioned captures table, admin tools,
automatic deployment from CI once a hosting target is chosen.
