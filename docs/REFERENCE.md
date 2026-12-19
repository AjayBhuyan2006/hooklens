# HookLens – detailed reference (phase by phase)

> **Note (Phase 10+):** email confirmation now uses a 4-digit code instead of an emailed link; where this reference still says "link" or `EMAIL_VERIFICATION_HOURS`, read the README section "Email verification and real email".
>
> This is the long reference written phase by phase. Start with the main [README](../README.md) and the [deployment guide](DEPLOYMENT.md). Relative commands below assume the project root as the working folder.

- **Phase 1:** project foundation (FastAPI, PostgreSQL, SQLModel models, Alembic, tests).
- **Phase 2:** hook management APIs (create, list, get, update, delete).
- **Phase 3:** webhook catcher (`/hook/{token}` receives and stores any HTTP request).
- **Phase 4:** React dashboard (`frontend/`) and the read APIs for captured requests.
- **Phase 5:** webhook relay: captured requests are forwarded to the hook's relay URL and every attempt is recorded.
- **Phase 6:** webhook replay: send a saved request to the relay URL again, on demand, from the dashboard.
- **Phase 7:** persistent delivery queue in PostgreSQL, a separate worker process and automatic retries with backoff.
- **Phase 8:** accounts and ownership, HMAC webhook signatures, SSRF-safe delivery, rate limiting and a security review (see "Accounts and security (Phase 8)").
- **Phase 9:** pgAdmin database GUI, email verification, Sign in with Google, and a persistent login with a 10-day sliding expiry (see "Database GUI, email verification, Google sign-in and persistent login (Phase 9)"; it replaces the Phase 8 token login).
- **Phase 9B:** advanced request search, dashboard analytics with charts, cURL export, data retention, hook and delivery management with manual retry (see "Advanced features and analytics (Phase 9B)").

## Requirements

- Python 3.11+
- Docker Desktop (for PostgreSQL)
- Node.js 20.19+ or 22.12+ (for the dashboard in `frontend/`; check with `node --version`)

## Setup (Windows PowerShell)

```powershell
# 1. Create and activate a virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1
# If activation is blocked: Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass

# 2. Install dependencies
pip install -r requirements.txt

# 3. Create your .env file, then edit POSTGRES_PASSWORD (and POSTGRES_PORT if 5432 is taken)
#    and set AUTH_SECRET_KEY (Phase 8; the API will not start without it):
#    python -c "import secrets; print(secrets.token_urlsafe(48))"
Copy-Item .env.example .env

# 4. Start PostgreSQL
docker compose up -d db

# 5. Create / update the tables (run this again after every update)
alembic upgrade head

# 6. Run the API (terminal 1)
uvicorn app.main:app --reload

# 7. Run the delivery worker (terminal 2: same folder, virtual environment active)
python -m app.worker
```

Since Phase 7 the API only **queues** deliveries. Without the worker running, relayed requests are captured but stay
*Waiting* until you start it. See "Worker and retries (Phase 7)" below.

## Swagger UI

With the server running, open **http://127.0.0.1:8000/docs**.

1. Expand **hooks** and click **POST /api/hooks**.
2. Click **Try it out**, edit the JSON body (or send `{}`), then **Execute**.
3. Copy the returned `id` and use it in the other endpoints (GET, PATCH, DELETE).
4. Copy the returned `token` (or `webhook_url`) to send test webhooks to the **webhook** section's
   `/hook/{token}` operations.

ReDoc is available at http://127.0.0.1:8000/redoc.

## Configuration

Set in `.env` (see `.env.example`):

| Variable | Required | Purpose |
|---|---|---|
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | yes | Database credentials |
| `POSTGRES_HOST`, `POSTGRES_PORT` | no (`localhost`, `5432`) | Database location |
| `PUBLIC_BASE_URL` | no (`http://localhost:8000`) | Used to build `webhook_url` |
| `MAX_BODY_BYTES` | no (`1048576`, i.e. 1 MiB) | Largest webhook body that will be captured |
| `CORS_ORIGINS` | no (`http://localhost:5173,http://127.0.0.1:5173`) | Browser pages allowed to call the API (comma separated) |
| `AUTH_SECRET_KEY` | yes | Signs the short-lived Google sign-in cookie (32+ random characters) |
| `SESSION_IDLE_DAYS`, `SESSION_ABSOLUTE_DAYS`, `SESSION_TOUCH_MINUTES`, `MAX_SESSIONS_PER_USER` | no (`10`, `30`, `5`, `10`) | Persistent login (Phase 9) |
| `FRONTEND_BASE_URL` | no (`http://localhost:5173`) | Where the dashboard is: emailed links and Google redirects point here |
| `RETENTION_DAYS`, `RETENTION_MAX_DAYS`, `RETENTION_INTERVAL_MINUTES`, `RETENTION_BATCH_SIZE`, `RETENTION_MAX_BATCHES` | no (`0` = keep forever, `365`, `60`, `500`, `200`) | Data retention (Phase 9B) |
| `EMAIL_BACKEND`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_STARTTLS`, `EMAIL_FROM` | no (`console`) | How verification emails are sent (Phase 9) |
| `EMAIL_CODE_MINUTES`, `EMAIL_CODE_MAX_ATTEMPTS`, `EMAIL_CHECK_DELIVERABILITY` | no (`24`, `true`) | Link lifetime; DNS check of the email domain |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI` | no (unset) | Sign in with Google; the button shows only when id and secret are set |
| `PGADMIN_DEFAULT_EMAIL`, `PGADMIN_DEFAULT_PASSWORD`, `PGADMIN_PORT` | only for pgAdmin | Login of the optional pgAdmin container |
| `RELAY_SECRET_KEY` | no (unset) | Encrypts sensitive headers so they can be forwarded. Without it they are not forwarded |
| `RELAY_ALLOW_PRIVATE_DESTINATIONS` | no (`false`) | `true` allows relay URLs on localhost / private networks. For local testing only |
| `RELAY_TIMEOUT_SECONDS` | no (`10`) | How long to wait for the destination (1-60) |
| `WORKER_POLL_INTERVAL` | no (`2`) | Seconds the worker sleeps when no job is due (0.05-60) |
| `DELIVERY_MAX_ATTEMPTS` | no (`5`) | Tries per delivery, the first one included (1-20). Read when a job is created |
| `DELIVERY_INITIAL_DELAY` | no (`5`) | Seconds to wait before the first retry; doubles after each failed try |
| `DELIVERY_MAX_DELAY` | no (`300`) | The longest wait between two tries, in seconds |
| `DELIVERY_JITTER_RATIO` | no (`0.2`) | Random spread on each wait (0.2 = plus or minus 20%) so retries do not all arrive together. `0` turns it off |
| `DELIVERY_JOB_LOCK_TIMEOUT` | no (`120`) | Seconds after which a job held by a silent worker is taken over. Must be at least `RELAY_TIMEOUT_SECONDS + 10` |
| `DELIVERY_EXTRA_RETRY_STATUS_CODES` | no (empty) | Extra HTTP statuses to retry, comma separated (400-599). Ordinary 4xx are not retried by default |

---

## Hook API (Phase 2)

Base path: `/api/hooks`. All bodies are JSON. **Since Phase 8 every endpoint needs a login** (see "Accounts and security (Phase 8)" for how to sign in from PowerShell or Swagger UI); each user sees only their own hooks.

### Hook object

| Field | Type | Notes |
|---|---|---|
| `id` | integer | |
| `name` | string or null | Optional label, 1–100 characters, whitespace trimmed |
| `token` | string | Secret, 43 URL-safe characters, generated by the server, never changes |
| `webhook_url` | string | `{PUBLIC_BASE_URL}/hook/{token}`: the URL to give to Stripe, GitHub, etc. |
| `relay_url` | string or null | Optional `http` or `https` URL, up to 2048 characters. Captured requests are forwarded to it (Phase 5). Localhost and private-network addresses are refused unless `RELAY_ALLOW_PRIVATE_DESTINATIONS=true` |
| `is_active` | boolean | `true` when created. Inactive hooks reject incoming webhooks |
| `created_at` | datetime | UTC, ISO 8601 |

Treat the `token` like a password: anyone who has it can send data to that hook.

### POST /api/hooks – create a hook

Both fields are optional. Unknown fields (including `token` and `is_active`) are rejected.

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/hooks `
  -ContentType "application/json" `
  -Body '{"name": "Stripe payments", "relay_url": "https://example.com/stripe"}'
```

Response `201 Created`:

```json
{
  "id": 1,
  "name": "Stripe payments",
  "token": "9L36wyV20BmLS6yz6GX8sq66JtMbsoTW524C8fRjYoc",
  "webhook_url": "http://localhost:8000/hook/9L36wyV20BmLS6yz6GX8sq66JtMbsoTW524C8fRjYoc",
  "relay_url": "https://example.com/stripe",
  "is_active": true,
  "created_at": "2026-12-10T05:57:35.455439Z"
}
```

### GET /api/hooks – list hooks

Newest first. Query parameters: `skip` (default 0, 0 or more) and `limit` (default 50, 1 to 100).

```powershell
Invoke-RestMethod "http://127.0.0.1:8000/api/hooks?skip=0&limit=10"
```

Response `200 OK`: a JSON array of hook objects (`[]` if there are none).

### GET /api/hooks/{hook_id} – get one hook

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/hooks/1
```

Response `200 OK`: one hook object. If the hook does not exist, `404 Not Found`: `{ "detail": "Hook not found" }`.

### PATCH /api/hooks/{hook_id} – update a hook

Send only the fields you want to change: `name`, `relay_url`, `is_active`. Fields you leave out are not touched.
Send `null` for `name` or `relay_url` to clear it. `is_active` cannot be `null`. The `token` cannot be changed.

```powershell
Invoke-RestMethod -Method Patch -Uri http://127.0.0.1:8000/api/hooks/1 `
  -ContentType "application/json" -Body '{"is_active": false}'
```

Response `200 OK`: the updated hook object.

### DELETE /api/hooks/{hook_id} – delete a hook

```powershell
Invoke-RestMethod -Method Delete -Uri http://127.0.0.1:8000/api/hooks/1
```

Response `204 No Content`. Deleting a hook also deletes its captures and their delivery attempts. This cannot be undone.

### Hook API status codes

| Code | Meaning |
|---|---|
| 200 | Success (list, get, update) |
| 201 | Hook created |
| 204 | Hook deleted |
| 404 | Hook does not exist |
| 422 | Validation error: bad URL, bad name, unknown field, bad `skip`/`limit`, bad `hook_id` |

`relay_url` must be a well-formed `http` or `https` URL. Since Phase 5 it must also not point at `localhost` or a
private network (see "SSRF protection for relay and replay" in the Phase 8 section).

---

## Webhook catcher (Phase 3)

### How receiving works

```
Stripe / GitHub / curl ──► /hook/{token} ──► find hook by token ──► read body (size-checked)
                                                    │                        │
                                       404 unknown / 403 inactive      413 too large
                                                                             ▼
                                                  redact headers, normalise query ──► save Capture
                                                                                           ▼
                                                              200 {"message": ..., "capture_id": 123}
```

1. A service sends any HTTP request to `{PUBLIC_BASE_URL}/hook/{token}` (the `webhook_url` of a hook).
2. The token is looked up in PostgreSQL. Unknown token or deleted hook → `404`. Inactive hook → `403`.
3. The body is read with a size limit (see below). The body is **never parsed**, so invalid JSON, binary
   data or any content type is accepted.
4. The request is saved as a `Capture` row and committed. **Only then** is the success response sent. If the
   database write fails the sender gets `503` and (if it is a well-behaved webhook sender) retries later.
5. The response never depends on any relay or forwarding (forwarding is done later by the worker, after the response).

### Supported methods

`GET`, `POST`, `PUT`, `PATCH`, `DELETE`, `OPTIONS` and `HEAD` are all captured by the same handler.
Other methods (for example `TRACE`) get `405`. A trailing slash (`/hook/{token}/`) is answered with a `307`
redirect to the URL without it. Clients that follow redirects end up in the right place, but many webhook senders
do not, so always configure them with the exact `webhook_url`.

### Responses

Success `200 OK`:

```json
{ "message": "Webhook captured successfully", "capture_id": 123 }
```

| Code | Meaning |
|---|---|
| 200 | Captured and saved |
| 400 | Invalid `Content-Length` header, or the client disconnected while sending |
| 403 | The hook exists but is inactive (`{"detail": "Hook is inactive"}`) |
| 404 | Unknown token, or the hook was deleted (`{"detail": "Hook not found"}`) |
| 405 | Method not supported |
| 413 | Body larger than `MAX_BODY_BYTES` |
| 503 | The capture could not be saved; the sender should retry |

### What is saved (the `captures` table)

| Column | Content |
|---|---|
| `id` | Returned to the sender as `capture_id` |
| `hook_id` | The hook the request was sent to |
| `method` | `POST`, `GET`, ... |
| `path` | The request path, e.g. `/hook/<token>` |
| `headers` | JSONB. Lower-case names, redacted secrets (below). A header sent twice is joined with `", "` |
| `query_params` | JSONB. `{"name": ["value", ...]}`: every value is a list, so repeated parameters are kept |
| `body` | **`bytea`: the raw bytes exactly as received** |
| `body_size` | Length of `body` in bytes |
| `ip_address` | The sender's address as seen by the server |
| `received_at` | UTC time the request arrived (taken before the body is read) |

Example `headers` and `query_params` for `POST /hook/<token>?tag=a&tag=b`:

```json
{ "content-type": "application/json", "user-agent": "curl/8.5.0", "authorization": "[REDACTED]" }
{ "tag": ["a", "b"] }
```

Things that are intentionally *not* preserved: the order of headers/parameters (JSONB does not keep key order),
and a NUL character (`%00`) in a query string or header, which JSONB cannot store, is saved as the text `\x00`.

### How the body is stored (and why)

The body is saved as raw bytes in a PostgreSQL `bytea` column. Nothing is decoded, re-encoded or parsed on the way in.

- **Exact:** JSON with odd spacing, invalid UTF-8, images, protobuf, multipart files all round-trip byte for byte.
  This matters because services such as Stripe and GitHub sign the exact bytes, and replay (Phase 6) must
  resend exactly what was received.
- **No "encoding" column is needed**, because the stored form is always the same: bytes. *Displaying* a body
  (as text if it is valid UTF-8, otherwise as hex or base64) is the job of the future inspector, at read time.
- Alternatives rejected: storing text (breaks on binary and changes bytes), base64 text (33% larger and
  needs encode/decode everywhere), and JSONB (only valid for JSON bodies).
- `body_size` is stored separately so lists can show sizes without loading bodies. PostgreSQL compresses large
  values automatically (TOAST).

### Header redaction

These headers keep their **name** but their value is replaced by `[REDACTED]` before anything is saved. The original
value is never stored, logged or returned:

`Authorization`, `Proxy-Authorization`, `Cookie`, `Set-Cookie`, `X-Api-Key`, `Api-Key`, `X-Auth-Token`,
`X-Access-Token`, `X-CSRF-Token`, `X-XSRF-Token`

Any other header whose name contains `token`, `secret`, `password`, `api-key` or `apikey` is redacted too
(for example `X-My-App-Secret`). Matching is case-insensitive. Signature headers such as `Stripe-Signature` and
`X-Hub-Signature-256` are **not** secrets by themselves, so they are kept; they are useful when debugging.

Since Phase 5, the relay needs the real values. They are kept in a separate, encrypted column that no API returns; see "Relay (Phase 5) > Secret headers".

Query-string values are not redacted. Do not put secrets in query strings you send to a hook.

### Body size limit

`MAX_BODY_BYTES` (default `1048576` = 1 MiB). A bigger request gets `413 Payload Too Large` and nothing is saved.

- If the request declares a `Content-Length` over the limit it is refused **without reading the body**.
- Otherwise (chunked uploads, wrong header) the body is read in chunks and counted, and reading stops as soon
  as the limit is passed, so a huge upload cannot use up memory.
- A body of exactly `MAX_BODY_BYTES` is accepted.

To change it, set `MAX_BODY_BYTES` in `.env` and restart the server.

### Sender IP and logging

- `ip_address` is the address of whatever connected to the server. Behind a reverse proxy this is the proxy's address.
  To trust `X-Forwarded-For`, run uvicorn with `--proxy-headers --forwarded-allow-ips <proxy ip>`.
  It is not trusted by default because anyone can forge that header.
- uvicorn's access log normally prints the full path, which would write every token to the log. HookLens masks it:
  you will see `POST /hook/*** HTTP/1.1`.
- The application does not log request bodies, header values or tokens.

### Try it in PowerShell

Create a hook and keep it in a variable:

```powershell
$hook = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/hooks `
  -ContentType "application/json" -Body '{"name": "my first hook"}'
$hook.webhook_url
```

Send some requests:

```powershell
# JSON
Invoke-RestMethod -Method Post -Uri $hook.webhook_url -ContentType "application/json" `
  -Body '{"event": "payment.succeeded", "amount": 1999}'

# Plain text
Invoke-RestMethod -Method Post -Uri $hook.webhook_url -ContentType "text/plain" -Body "hello from PowerShell"

# Form data
Invoke-RestMethod -Method Post -Uri $hook.webhook_url -Body @{ name = "Ada"; note = "hi there" }

# Other methods, query parameters (including a repeated one) and an empty body
Invoke-RestMethod -Method Put    -Uri "$($hook.webhook_url)?tag=a&tag=b"
Invoke-RestMethod -Method Delete -Uri $hook.webhook_url
Invoke-RestMethod -Method Get    -Uri $hook.webhook_url

# Custom headers (Authorization will be stored as [REDACTED])
Invoke-RestMethod -Method Post -Uri $hook.webhook_url -ContentType "application/json" -Body '{"a":1}' `
  -Headers @{ Authorization = "Bearer my-secret-token"; "X-Source" = "demo" }

# Binary file
[System.IO.File]::WriteAllBytes("$PWD\sample.bin", [byte[]](0..255))
Invoke-RestMethod -Method Post -Uri $hook.webhook_url -InFile .\sample.bin -ContentType "application/octet-stream"
```

Each successful call prints `message` and `capture_id`.

Errors and limits, using `curl.exe` (the `.exe` matters: plain `curl` in PowerShell is a different command) with `-i`
to show the status line:

```powershell
# 413: body over the limit
[System.IO.File]::WriteAllBytes("$PWD\big.bin", (New-Object byte[] 2097152))
curl.exe -i -X POST --data-binary "@big.bin" $hook.webhook_url

# 404: unknown token
curl.exe -i -X POST -d "x" http://127.0.0.1:8000/hook/not-a-real-token

# 403: inactive hook
Invoke-RestMethod -Method Patch -Uri "http://127.0.0.1:8000/api/hooks/$($hook.id)" `
  -ContentType "application/json" -Body '{"is_active": false}'
curl.exe -i -X POST -d "x" $hook.webhook_url
```

The same with curl on any system: `curl -X POST -H "Content-Type: application/json" -d '{"a":1}' <webhook_url>`.
(In Windows PowerShell, JSON with quotes is easier to send with `Invoke-RestMethod` or with `-d "@file.json"`.)

### Look at what was captured

There is no dashboard yet. Query the database directly (use your own `POSTGRES_USER` / `POSTGRES_DB` from `.env`):

```powershell
docker exec hooklens-db psql -U hooklens_user -d hooklens -c "SELECT id, method, body_size, query_params, headers FROM captures ORDER BY id DESC LIMIT 5"
docker exec hooklens-db psql -U hooklens_user -d hooklens -c "SELECT id, encode(body, 'escape') AS body FROM captures ORDER BY id DESC LIMIT 5"
```

---

## Dashboard and capture APIs (Phase 4)

### Run it (Windows PowerShell)

You need **two terminals** (PowerShell windows, prompt starting with `PS`): one for the API, one for the dashboard.

```powershell
# Terminal 1: the API (from the project folder, virtual environment active)
cd D:\Projects\hooklens
.\.venv\Scripts\Activate.ps1
docker compose up -d db
alembic upgrade head
uvicorn app.main:app --reload

# Terminal 2: the dashboard (first time only: npm install)
cd D:\Projects\hooklens\frontend
npm install
npm run dev
```

| What | URL |
|---|---|
| Dashboard | http://localhost:5173 |
| API | http://localhost:8000 |
| Swagger UI | http://localhost:8000/docs |

The dashboard must run on port **5173** (Vite refuses to pick another port), because that is the origin the API allows.
If you need a different origin, add it to `CORS_ORIGINS` in `.env` and restart the API.

If the API is not on port 8000 of the same host name as the dashboard, copy `frontend\.env.example` to `frontend\.env` and set `VITE_API_BASE_URL` (use the same host name as the dashboard's address: since Phase 8 the login cookie is not kept across `localhost` and `127.0.0.1`).
Only variables starting with `VITE_` reach the browser, so **never put a secret in that file**.

### Frontend commands

```powershell
cd D:\Projects\hooklens\frontend
npm run dev        # development server with hot reload
npm test           # unit and component tests (Vitest)
npm run lint       # ESLint
npm run build      # production build into frontend\dist
```

### New API endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/hooks/{hook_id}/captures?skip=0&limit=50` | One hook's captured requests, newest first (no bodies) |
| GET | `/api/hooks/{hook_id}/captures/{capture_id}` | One request in full: headers, query parameters, body |
| GET | `/api/captures?skip=0&limit=20` | Newest requests across all hooks (used by the overview) |

- `limit` is 1-100. A capture is only returned through **its own hook**: asking for it under another hook's id is a `404`, the same as an id that does not exist.
- The list endpoints (these three and `GET /api/hooks`) return a plain JSON array and put the total in an **`X-Total-Count`** response header, so pagination works without changing the Phase 2 response shape.
- List responses never load request bodies from the database (`body_size` is stored separately for this reason).
- The detail response has `body` and `body_encoding`: `"utf-8"` when the body is valid text, otherwise `"base64"`.
- No new migration was needed.

### How the dashboard is built

```
frontend/src/
  main.jsx            starts React, wraps the app in the router and the toast provider
  App.jsx             the route table
  layouts/            sidebar + top bar shared by every page
  pages/              one component per screen (Dashboard, Hooks, HookDetail, Capture, NotFound)
  components/
    ui/               small reusable pieces: Button, Dialog, Tabs, Pagination, toasts, empty/error states
    hooks/            create/edit and delete dialogs
    captures/         request table and the request inspector
  services/           api.js (Axios), hookService.js, captureService.js
  hooks/              custom React hooks (useFetch, useClipboard, useToast, useNewIds)
  utils/              pure helpers (formatting, JSON/body handling, validation), unit tested
```

**React.** The screen is a tree of components. A page owns its data and passes it down as props; small `ui/` components know
nothing about HookLens and only draw things. State lives in the lowest component that needs it (for example, the form fields live inside the dialog).

**Axios.** `services/api.js` creates one Axios instance with the base URL (`VITE_API_BASE_URL`, default `http://<the page's host name>:8000`), `withCredentials` (the login cookie), the `X-Requested-By` header and a
15 second timeout. Its response interceptor turns every failure into one `ApiError` with a readable message: FastAPI's `detail`,
per-field validation messages for `422`, or "Cannot reach the API" when the server is down. Components never see raw Axios errors.
`hookService.js` and `captureService.js` hold one function per endpoint, so pages never write URLs.

**React Router.** The address bar is the source of truth for what is on screen: `/` overview, `/hooks`, `/hooks/:hookId`,
`/hooks/:hookId/captures/:captureId`. A page reads `:hookId` with `useParams`, so refreshing the browser or sharing a link works.
Links navigate without reloading the page.

**CORS.** A page at `localhost:5173` calling an API at `127.0.0.1:8000` is a *cross-origin* request, and browsers block the response
unless the API says it is allowed. FastAPI's `CORSMiddleware` answers the browser's preflight (`OPTIONS`) request and adds
`Access-Control-Allow-Origin` for the origins in `CORS_ORIGINS` only. It also exposes `X-Total-Count`, because browsers hide
custom response headers from JavaScript by default. CORS protects the *browser user*; it is not authentication and does not stop
curl or other servers from calling the API.

**Data flow, for example "open a hook":**

1. The URL changes to `/hooks/12`; React Router renders `HookDetailPage` with `hookId = "12"`.
2. `useFetch` calls `getHook(12)` and `listCaptures(12, ...)` through the Axios instance.
3. The browser sends `GET /api/hooks/12/captures`; FastAPI's router -> service -> repository run a query and return JSON plus `X-Total-Count`.
4. `useFetch` stores the result, the page re-renders with a table; a failure becomes an `ErrorState` with "Try again".
5. A click on a row navigates to `/hooks/12/captures/5`, and the same cycle runs for the inspector.

There is no automatic polling. Press **Refresh** to see new requests (the ones that arrived glow briefly).

### Things to know

- **Webhook URLs contain a secret token.** The full URL is shown only on a hook's own page (so you can copy it). Tables and the inspector shorten it (`/hook/AbCd…WxYz`).
- Sensitive headers (for example `Authorization`) were never stored in the first place (Phase 3), so the inspector shows them as "redacted".
- **Preflight side effect:** a browser-based CORS preflight (an `OPTIONS` request with `Origin` and `Access-Control-Request-Method` headers)
  sent to `/hook/{token}` from an origin that is not in `CORS_ORIGINS` is answered by the CORS layer and is **not captured**.
  Plain `OPTIONS` requests (curl, servers) are still captured. Real webhook providers call from servers, so this does not affect them.
- Relay (forwarding) arrived in Phase 5 and manual replay in Phase 6, see below. Persistent workers and automatic retries arrived in Phase 7. Phase 8 added accounts, HMAC verification and complete SSRF protection (below). Not built: analytics, cloud deployment.

---

## Relay (Phase 5)

### What "relay" means

A hook can have a **relay URL**. When a request arrives at the hook, HookLens still captures it first, exactly as before,
and then **forwards a copy** to the relay URL, like a mail forwarder. The destination (your own server, for example) receives
the same method, body, query string and headers that the original sender used. HookLens records what happened in a
`delivery_attempts` row so you can see it in the dashboard.

```
sender --POST /hook/{token}--> HookLens
                                 1. save the Capture
                                 2. relay URL set?  yes -> save a "pending" delivery job (same transaction as the capture)
                                 3. answer the sender: 200 {"message": "Webhook captured successfully", ...}
                                 4. (afterwards, by the worker process) forward to the relay URL, record the result
```

The answer in step 3 **never depends on the destination**. If your server is down, slow or returns 500, the sender still
gets `200` (and does not retry and create duplicates), and the capture is kept. A hook without a relay URL is only captured.

### Configure a destination

* In the dashboard: **New hook** or **Edit** has a *Relay URL* field. Leave it empty to only capture.
* Through the API: `relay_url` on `POST /api/hooks` or `PATCH /api/hooks/{id}` (send `null` to turn relay off).
* The change applies to requests that arrive afterwards. Attempts keep the destination they used.

### What is forwarded

| Part | Behaviour |
|---|---|
| Method | The original one (GET, POST, PUT, PATCH, DELETE, OPTIONS, HEAD). |
| Body | The **raw bytes**, exactly as captured. Nothing is parsed or re-encoded, so JSON spacing, form data and binary survive. |
| Query string | Added to the relay URL, after any query the relay URL already has. Repeated names and empty values are kept. Order **between different names** is not guaranteed (see Limitations). |
| Headers | Everything except the list below. |
| Path after `/hook/` | Not used. The request goes to the relay URL itself. |

Headers that are **not** forwarded:

* hop-by-hop headers, which describe one connection and not the message: `Connection` (and any header it names), `Keep-Alive`,
  `Proxy-Authenticate`, `Proxy-Authorization`, `Proxy-Connection`, `TE`, `Trailer`, `Transfer-Encoding`, `Upgrade`;
* `Host` and `Content-Length`: they are recalculated for the new request (a stale `Host` would be wrong, a stale
  `Content-Length` would corrupt the body);
* `Accept-Encoding`: HookLens asks the destination for an uncompressed reply so it can store a safe preview.

Other behaviour: redirects are **not followed** (a `3xx` is recorded as a failed attempt), the timeout is
`RELAY_TIMEOUT_SECONDS` (default 10 s, for connecting and for each read/write), and environment proxy settings are ignored.

### Secret headers (Authorization, cookies, API keys)

Phase 3 stores sensitive headers as `[REDACTED]`, so the inspector can never leak them. A relay, however, must send the
**real** value, or your server would reject the request. The design:

* the readable copy in `captures.headers` stays `[REDACTED]` (this is all any API returns);
* if the hook has a relay URL **and** `RELAY_SECRET_KEY` is set, the real values are also stored **encrypted** (Fernet,
  AES + HMAC) in `captures.relay_secrets`. That column is never put in any response schema, never logged, and is not loaded
  by list queries. The key lives only in your environment, so a copy of the database alone does not reveal the secrets;
* **without `RELAY_SECRET_KEY` nothing secret is stored and sensitive headers are simply not forwarded.** That is the safe
  default; the request is still forwarded without them;
* a request to a hook without a relay URL never stores secrets;
* the secrets are deleted together with the capture or hook. If you rotate the key, old captures can still be forwarded but
  without their secret headers.

Generate a key once and put it in `.env`:

```powershell
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# then add to .env:  RELAY_SECRET_KEY=<the printed value>
```

### How delivery attempts are stored (`delivery_attempts`)

| Column | Meaning |
|---|---|
| `capture_id`, `attempt_number` | Which request, and which try (1, 2, ... unique per capture). Attempt 1 is the automatic delivery; every manual replay (Phase 6) adds the next number |
| `kind` | `initial` (the automatic delivery when the request arrived) or `replay` (someone pressed Replay). Added in Phase 6; older rows are `initial` |
| `status` | `pending` (queued) -> `processing` (HTTP request running) -> `success` (destination answered 2xx) or `failed` |
| `destination_url` | The address used. Copied from the hook, so editing the hook later does not rewrite history |
| `response_status_code` | The destination's HTTP status, or empty if it never answered |
| `response_preview` | The first 2048 bytes of the destination's reply as text (binary or compressed replies are replaced by a note). The rest is never downloaded |
| `error_message` | A fixed, safe sentence such as "The destination answered with HTTP 500." or "Could not connect to the destination ...". Never raw library errors, which can contain URLs |
| `attempted_at` / `started_at` / `completed_at` / `duration_ms` | Created, HTTP request started, finished, and how long it took |

`failed` covers: HTTP 3xx, 4xx and 5xx answers, connection errors, timeouts, an unresolvable name, and a blocked destination.
The capture row is **never** deleted or changed by a failed relay.

### API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/hooks/{hook_id}/captures/{capture_id}/deliveries` | The delivery history of one request, oldest attempt first. `[]` means it was not relayed. 404 if the capture is not this hook's |
| GET | `/api/hooks/{hook_id}/captures` and `.../captures/{capture_id}` and `/api/captures` | Each item now has `delivery_status` (status of the newest attempt, or `null`) |

### Try it locally (PowerShell)

Relay needs somewhere to send requests to. `tools\relay_receiver.py` is a tiny server that prints whatever it receives.
Because it runs on your own machine (`127.0.0.1`), you must switch on `RELAY_ALLOW_PRIVATE_DESTINATIONS` for this test.

```powershell
# 1. Add these lines to .env (RELAY_SECRET_KEY from the command above), then update dependencies and the database
#      RELAY_SECRET_KEY=<generated key>
#      RELAY_ALLOW_PRIVATE_DESTINATIONS=true
cd D:\Projects\hooklens
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
docker compose up -d db
alembic upgrade head

# 2. Terminal A: the receiver
python tools\relay_receiver.py

# 3. Terminal B: the API (stop it with Ctrl+C and start again after changing .env)
uvicorn app.main:app --reload

# 4. Terminal C: the delivery worker (since Phase 7 it is the worker that forwards requests)
python -m app.worker

# 5. Terminal D: the dashboard
cd frontend; npm install; npm run dev
```

Then in the dashboard (http://localhost:5173) create a hook with the relay URL `http://127.0.0.1:9000/ok`,
and in a fifth PowerShell window send a request to the hook's URL:

```powershell
Invoke-RestMethod -Method Post -Uri "http://localhost:8000/hook/<your token>?source=test" `
  -ContentType "application/json" -Headers @{ Authorization = "Bearer demo-secret" } `
  -Body '{"hello":"world"}'
```

Terminal A prints the forwarded request (including the `authorization` header, because the receiver prints everything).
In the dashboard press **Refresh** on the hook page: the request shows **Delivered**. Open it and choose the **Delivery** tab.
Headers in the inspector still show Authorization as *redacted*.

Try the failure cases by editing the hook's relay URL: `http://127.0.0.1:9000/status/500` (destination error),
`http://127.0.0.1:9999/x` (nothing listening: connection failure), `http://127.0.0.1:9000/slow` (the receiver waits 15 s: timeout),
`http://127.0.0.1:9000/redirect` (302: not followed). The sender's response is `200` every time.

### Safety (basic protection only)

* Only `http` and `https` addresses are accepted.
* Addresses on `localhost`, `*.local`, `*.internal`, loopback, private (`10.x`, `172.16-31.x`, `192.168.x`), link-local
  (`169.254.x`, the cloud metadata address) and other non-public ranges are refused, **when the hook is saved** (422 on the
  `relay_url` field) and **again at delivery time** after resolving the host name (so a public-looking name that points to a
  private address is caught). `RELAY_ALLOW_PRIVATE_DESTINATIONS=true` switches this off, for local testing only.
* Redirects are never followed, so a destination cannot bounce HookLens (and the headers it sends) to an unchecked address.
* Error messages stored for the dashboard are fixed sentences. Logs contain attempt ids and status only: no URLs, headers,
  bodies or tokens.

**Phase 8 closed the main gaps of this basic protection** (DNS rebinding, the connection-level check, IPv6 forms): see "SSRF protection for relay and replay" in the Phase 8 section, including what is still not covered (no host allow-list, no port limits).

### Background execution (changed in Phase 7)

Phase 5 ran deliveries with FastAPI `BackgroundTasks` in the server's memory, which lost work on a restart and never
retried. **Phase 7 replaced that**: deliveries are rows in a PostgreSQL queue handled by a separate worker process, with
automatic retries and crash recovery. See "Worker and retries (Phase 7)".

Other limitations: the order of query parameters with **different names** can change when forwarding (they are stored in
PostgreSQL JSONB, which does not keep key order; the order of repeated values of one name is kept), and repeated headers
are forwarded as one header with the values joined by ", ".

### Dashboard changes

* Hook page: a *Relay* row (the destination, or "Not configured") and a *Relay* column in the requests table with the
  status of each request (Waiting, Sending, Retry scheduled, Delivered, Failed, or a dash when it was not relayed).
* Request inspector: a **Delivery** tab with every attempt: destination, delivery status, destination HTTP status, start and
  finish time, duration, error, and the first part of the destination's reply. It has its own loading, error and empty states
  and a Refresh button. Since Phase 7 it shows delivery *jobs* (see below) and refreshes itself while one is unfinished.

---

## Replay (Phase 6)

### What replay means

Replay sends a request that HookLens **already captured** to the hook's relay URL **again**, when you ask for it.

* It is sent **from HookLens to your destination**. Stripe, GitHub or whoever sent the original request is **not** contacted.
* **No new capture** is created. The same capture simply gets one more delivery attempt.
* Nothing is replayed automatically. There are no scheduled retries: every replay is a button press followed by a confirmation.

**Initial delivery vs. replay.** The *initial delivery* (attempt 1, `kind = initial`) happens by itself right after the request
arrives, if the hook has a relay URL. A *replay* (`kind = replay`) is a later attempt you start by hand, for example after you
fixed a bug in your destination, or to test it again. Both use exactly the same code to build and send the request; they differ
only in what started them. Both stay in the history, and replays never overwrite the original attempt.

### How to replay in the dashboard

1. Open a hook and click a request (or open the request page directly).
2. Click **Replay** at the top of the inspector.
3. Read the confirmation. It shows the method and the destination, and warns that the destination may process the event twice.
4. Click **Replay request**. The inspector switches to the **Delivery** tab, a toast says "Replay started", and another toast
   reports the result (delivered with the HTTP status, or failed with the reason).
5. The **Delivery** tab shows a history table (attempt number, type, status, HTTP status, time, duration) and one card per
   attempt. Original deliveries are tagged *Original delivery*, replays *Manual replay*.

A replay is refused (the dialog explains why) when the hook is **inactive**, when it has **no relay URL**, when the relay URL is no
longer allowed, or while the request's previous attempt is **still running** (this also stops an accidental double click).

### Why duplicate processing can happen, and how idempotency helps

HookLens cannot know what your destination does with a request. If the destination already handled the original, handling the
replay means it sees **the same event twice**: a payment could be recorded again, an email sent twice, a row inserted twice.

The defence belongs in the destination: make handlers **idempotent**, meaning that handling the same event again has no extra effect.
The usual ways are to remember the event id that the sender includes (for example Stripe's `evt_...` in the body) and ignore
ids already processed, or to use a database unique constraint on that id, or to write operations as "set to X" instead of
"add X". Replaying is only safe for destinations built like that. Do not assume it is safe for payments or other operations that
cannot be repeated.

### What exactly is sent

| Part | Replay behaviour |
|---|---|
| Method | The original method |
| Destination | The hook's relay URL **as it is now** (not necessarily the one used for the original delivery; each attempt records the URL it actually used). The original path `/hook/<token>` is never sent, because it contains the hook's secret token |
| Query parameters | The original ones, each sent once, added after any parameters already in the relay URL |
| Body | The stored raw bytes, never re-encoded or turned into JSON. Binary and empty bodies work |
| Headers | The stored ones, minus hop-by-hop headers (`Connection`, `Keep-Alive`, `Transfer-Encoding`, ...), `Host`, `Content-Length` and `Accept-Encoding`, which are rebuilt for the new request. Non-ASCII header bytes are restored exactly |
| Redirects / timeout | Not followed / `RELAY_TIMEOUT_SECONDS`, same as the first delivery |

### Sensitive headers: what is and is not available

Since Phase 3, values of headers such as `Authorization` are stored as `[REDACTED]`. HookLens does **not** pretend they can be
recovered. Three cases:

1. **Held encrypted (Phase 5).** If the hook had a relay URL and `RELAY_SECRET_KEY` was set when the request arrived, the real
   values were stored encrypted. A replay sends them again. The dialog lists these by name ("Sent again from encrypted storage").
2. **Not available.** For a request captured without a relay URL or without a key (or if the key was changed), the original value
   is gone. A replay does **not** send the header, and the dialog lists it as *not available*. It never sends the text `[REDACTED]`.
3. **Override for this replay.** For each unavailable header the dialog has a password-style field. Whatever you type is sent
   **in that one replay only**: it is stored **encrypted** on the replay job (needs `RELAY_SECRET_KEY`) only until the job has finished,
   then wiped. It is never in logs or any API response, and the next replay does not remember it. Via the API you can also override ordinary headers (for
   example to replace an expired signature header). `Host`, `Content-Length` and hop-by-hop headers cannot be overridden.

Header values are never returned by any replay endpoint, only header **names**.

### API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/hooks/{hook_id}/captures/{capture_id}/replay` | What a replay would do, without sending anything: `can_replay`, `blocked_reason`, `destination_url`, `method`, `stored_secret_headers` and `unavailable_headers` (names only) |
| POST | `/api/hooks/{hook_id}/captures/{capture_id}/replay` | Queue a replay. Optional JSON body `{"header_overrides": {"authorization": "Bearer ..."}}`. Returns **202** with the new delivery **job** (`job_type: "replay"`, `status: "pending"`); a worker sends it |
| GET | `/api/hooks/{hook_id}/captures/{capture_id}/deliveries` | Now also returns replays. Each attempt has `kind` |

Errors: **404** if the hook or capture does not exist, **or the capture belongs to a different hook** (one hook's capture can
never be replayed through another). **409** (`{"detail": "...", "code": "..."}`) when the hook is inactive (`hook_inactive`), has no
relay URL (`no_relay_url`), the URL is not allowed (`destination_not_allowed`) or the latest delivery of that request is still waiting, being sent or scheduled for a retry
(`delivery_in_progress`). **422** when a header override is not acceptable (an error never repeats the value you sent).

202 means *accepted*: the replay is queued and the worker sends it, so the outcome is read from
`.../jobs` (or `.../deliveries`), which is what the dashboard does. A replay is retried automatically like any delivery.

### Try it in PowerShell

With the Phase 5 setup running (receiver, API, dashboard) and a request already captured by a hook that has the relay URL
`http://127.0.0.1:9000/ok`:

```powershell
$hook = 1; $capture = 1     # the ids shown in the dashboard address bar
# What would happen? (sends nothing)
Invoke-RestMethod "http://localhost:8000/api/hooks/$hook/captures/$capture/replay"

# Replay it (202). Terminal A prints the request again
Invoke-RestMethod -Method Post "http://localhost:8000/api/hooks/$hook/captures/$capture/replay"

# Replay with a header value for this replay only
Invoke-RestMethod -Method Post "http://localhost:8000/api/hooks/$hook/captures/$capture/replay" `
  -ContentType "application/json" -Body '{"header_overrides":{"authorization":"Bearer new-token"}}'

# The history: attempt 1 is the original delivery, the others are replays
Invoke-RestMethod "http://localhost:8000/api/hooks/$hook/captures/$capture/deliveries" | Format-Table attempt_number, kind, status, response_status_code
```

### Limitations

* Since Phase 7 a replay is a persistent job: it survives restarts and is retried like an automatic delivery. It needs the
  worker to be running.
* The capture list's *Relay* column shows the state of the **newest** delivery job, so a failed replay shows *Failed* even if the
  original delivery succeeded. The Delivery tab has the whole history.
* No bulk replay and no scheduling: a replay is started by hand, one request at a time (the retries after it are automatic).
* Replays go through the same SSRF-safe connection layer as first deliveries (see the Phase 8 section).
* Sensitive values kept encrypted for replay stay until the capture or hook is deleted (they are needed for later replays).

---

## Worker and retries (Phase 7)

### The idea in plain words

Before Phase 7 the API forwarded requests itself, from memory, once. If it restarted mid-delivery the work was lost, and a
destination that was down for a minute meant a permanently failed delivery.

Now there are two programs that only talk through PostgreSQL:

```
                        PostgreSQL
 sender --> API  ----->  captures + delivery_jobs   <-----  worker (python -m app.worker)
            (saves the   (the "to do" list: one row           (picks a due job, sends it,
             job with     per delivery)                        writes the result, schedules a
             the capture)                                      retry if the failure was temporary)
```

* The **API** saves the capture and a *pending* delivery job in **one database transaction**: either both exist or neither
  does, so a job can never point at a capture that failed to save, and a saved capture is never forgotten. It then answers
  the sender at once. It does not send anything to the destination (replay works the same way).
* The **worker** is a separate process. It repeatedly asks PostgreSQL for a due job, sends it, records what happened and
  either finishes the job or schedules the next try. It is the only thing that contacts destinations.
* PostgreSQL **is** the queue. No Redis, no Celery. (Why: one less moving part, and the job is saved atomically with the
  capture, which a separate broker cannot do. The trade-off: polling every couple of seconds instead of instant push, and a
  busy database also does queue work. That is fine at this scale.)

### Tables

* `delivery_jobs`: **the work to do.** `capture_id`, `job_type` (`initial_delivery` or `replay`), `status`
  (`pending`, `processing`, `completed`, `failed`), `current_attempt`, `max_attempts`, `next_attempt_at`, `locked_at`,
  `lock_owner`, `created_at`, `updated_at`, `completed_at`, plus `delivery_id` (a UUID sent to the destination),
  `destination_url` (copied when the job is created) and `encrypted_overrides` (replay header values, wiped when the job
  ends). Indexes: `(status, next_attempt_at)` for "what is due", and a partial index on `locked_at` for jobs being processed.
* `delivery_attempts`: **what happened**, one row per real HTTP try, with `job_id` and `job_attempt` (1, 2, 3 within the
  job). Job state (the plan) and attempt history (the facts) are kept separate on purpose: a job changes, an attempt is
  written once.

`pending` with `current_attempt = 0` is *Waiting*. `pending` with `current_attempt > 0` is a **scheduled retry**
(the dashboard shows *Retry scheduled*). `failed` is **permanent**: no more tries (shown as *Failed permanently*).

### How the worker claims a job safely

Each loop does three short steps. The slow network call happens **between** database transactions, so no lock is held while
waiting for a destination.

1. **Claim** (transaction 1): `SELECT ... FOR UPDATE SKIP LOCKED` picks one job that is due (`pending` and
   `next_attempt_at <= now`, or `processing` with an expired lease) and no other worker has locked. `SKIP LOCKED` means two
   workers never wait for each other and never get the same row: the second simply gets the next job. The worker marks it
   `processing`, writes `lock_owner` and `locked_at` (the **lease**), adds 1 to `current_attempt`, creates the attempt row
   and commits.
2. **Send** the request (no transaction open).
3. **Finish** (transaction 2): save the outcome on the attempt, then move the job on: `completed`, back to `pending` with a
   new `next_attempt_at`, or `failed`. Only the worker that still holds the lease may change the job.

You can start as many workers as you like (`python -m app.worker` in several terminals, or
`docker compose up -d --scale worker=3`). Each worker processes one job at a time; scale by adding processes.

### Retry rules

| Outcome of a try | What happens |
|---|---|
| 2xx | job `completed` |
| connection error, timeout, DNS failure | **retry** |
| HTTP 408, 429 | **retry** |
| HTTP 5xx | **retry** |
| HTTP 400, 401, 403, 404, other 4xx | **no retry** (`failed`). The request itself is wrong and will not be fixed by waiting. Add codes to `DELIVERY_EXTRA_RETRY_STATUS_CODES` if you disagree |
| HTTP 3xx (redirects are not followed) | no retry |
| blocked destination (private network), invalid address | no retry |
| a retryable failure on the last allowed try | job `failed` (permanently) |

Wait before try *n + 1* (after try *n* failed): `delay = min(DELIVERY_INITIAL_DELAY * 2^(n-1), DELIVERY_MAX_DELAY)`,
then random jitter of plus or minus `DELIVERY_JITTER_RATIO` (never above the maximum). With the defaults the waits are
about 5 s, 10 s, 20 s, 40 s: five tries in roughly 75 seconds. (Why jitter: if a destination was down and 500 deliveries
failed together, without jitter all 500 retries would hit it in the same second.)

`Retry-After` headers are not read; the schedule above is always used.

### Crash recovery

A worker that is killed mid-delivery leaves its job `processing` with an old `locked_at`. Another worker takes any job whose
lease is older than `DELIVERY_JOB_LOCK_TIMEOUT` (default 120 s):

* the abandoned attempt is marked `failed` ("The worker stopped before this attempt finished ...") so the history is honest;
* the job gets its next try. If the abandoned try was the **last** allowed one, the job is closed as `failed` **without**
  sending again. That stops a request that crashes every worker that touches it from looping forever.
* if the first worker was only slow and finishes later, its result is still written to its own attempt row, but it can no
  longer change the job: the new owner decides.

### Shutdown

`Ctrl+C` (or `docker stop`, which sends SIGTERM) makes the worker **finish the delivery it is sending**, record it and then
exit. A second `Ctrl+C` exits at once; the job is then recovered by the lease rule above. The worker also survives
PostgreSQL being unavailable: it logs, waits and tries again.

### Delivery guarantee: at least once, not exactly once

HookLens promises that a captured request is **delivered at least once** (if the destination ever accepts it within the
allowed tries). It does **not** promise exactly once, and nothing that sends over a network can. Duplicates can happen:

* the destination processed the request but the answer was lost (timeout, dropped connection), so HookLens retries;
* a worker crashed after sending but before recording the result, so the job is recovered and sent again;
* someone pressed Replay.

So the destination should be **idempotent**: handling the same event twice must be safe (for example, remember event ids it
has already processed, or use "insert if not exists"). To make that possible every forwarded request carries:

| Header | Value | Stable across |
|---|---|---|
| `X-HookLens-Event-Id` | the capture id | the first delivery, every retry **and** every replay of that request |
| `X-HookLens-Delivery-Id` | the job's UUID | every retry of one job (a replay is a new job, so a new id) |
| `X-HookLens-Attempt` | 1, 2, 3 ... | the try number inside the job |

Use `X-HookLens-Event-Id` to deduplicate. Headers starting with `x-hooklens-` sent by the original sender are dropped, so they
cannot forge these.

### Run it (Windows PowerShell)

```powershell
pip install -r requirements.txt
alembic upgrade head                 # adds delivery_jobs (migration d7e2b5a91c34)

# Terminal 1: the API
uvicorn app.main:app --reload

# Terminal 2: the worker (same folder, virtual environment active)
python -m app.worker

# Terminal 3: the dashboard
cd frontend; npm run dev

# Optional: another worker, or a local destination to watch retries
python -m app.worker
python tools\relay_receiver.py
```

To watch retries quickly, put small values in `.env` and restart the worker and API:
`DELIVERY_INITIAL_DELAY=2`, `DELIVERY_MAX_DELAY=10`, `DELIVERY_MAX_ATTEMPTS=4`, `RELAY_ALLOW_PRIVATE_DESTINATIONS=true`.
Point a hook's relay URL at `http://127.0.0.1:9000/status/503` (always 503: retried, then *Failed permanently*) and at
`http://127.0.0.1:9000/status/404` (not retried), `http://127.0.0.1:9000/ok` (delivered). Send a webhook, then open the
**Deliveries** page or the request's **Delivery** tab.

```powershell
$hook = (Invoke-RestMethod -Method Post http://localhost:8000/api/hooks -ContentType 'application/json' `
  -Body '{"name":"retry test","relay_url":"http://127.0.0.1:9000/status/503"}')
Invoke-RestMethod -Method Post "http://localhost:8000/hook/$($hook.token)" -ContentType 'application/json' -Body '{"a":1}'
Invoke-RestMethod "http://localhost:8000/api/jobs/summary"
Invoke-RestMethod "http://localhost:8000/api/jobs?state=retrying" | Format-Table id, status, current_attempt, max_attempts, next_attempt_at
```

### API added in Phase 7

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/hooks/{hook_id}/captures/{capture_id}/jobs` | The delivery jobs of one request with their attempts, oldest first |
| GET | `/api/jobs?state=&hook_id=&skip=&limit=` | Jobs across all hooks, newest first. `state`: `pending`, `retrying`, `processing`, `completed`, `failed`. Total in `X-Total-Count` |
| GET | `/api/jobs/summary` | How many jobs are in each state |
| POST | `.../replay` | Now returns a **job** (202) instead of an attempt |

Never exposed by any endpoint: lock owner, encrypted overrides, header values.

### Docker

```powershell
docker compose up -d --build         # db, one-off migration, api (8000), worker, dashboard (5173)
docker compose logs -f worker
docker compose up -d --scale worker=3
docker compose up -d db              # only the database, to run everything else on your machine
docker compose down                  # keeps the data volume
```

The API and the worker use the same image and the same database settings from `.env`; inside Docker `POSTGRES_HOST` is set
to `db` automatically. The dashboard is built with `VITE_API_BASE_URL` (default `http://localhost:8000`, the address your
**browser** uses for the API). If the Vite dev server already uses port 5173, stop it or set `FRONTEND_PORT=8080` in `.env`.
Inside a container `localhost` means that container, so a relay URL on your own machine needs `host.docker.internal`
(and `RELAY_ALLOW_PRIVATE_DESTINATIONS=true`).

### Dashboard changes

* **Deliveries** page (sidebar): all jobs with state filters and counts (*Waiting*, *Retry scheduled*, *Sending*, *Delivered*,
  *Failed permanently*), tries ("2 of 5"), next try time. It refreshes every few seconds.
* Request inspector, **Delivery** tab: each delivery job (original or replay) with its state, "Try n of max", when the next
  try is due, and every attempt with HTTP status, time, duration, error and the start of the destination's reply. A waiting
  job tells you to check that the worker is running.
* Replay: confirms, queues the job, then reports delivered / retry scheduled / failed permanently.

### Limitations and things to know

* **No worker, no delivery.** Jobs wait safely in PostgreSQL and are sent when a worker starts.
* Clocks: `next_attempt_at` and lease times use the clock of whichever process wrote them. Run workers on machines with
  roughly synchronised clocks (a few seconds of difference is harmless; minutes are not).
* A job keeps the **destination chosen when it was created**; changing the hook's relay URL does not redirect jobs already
  waiting. `DELIVERY_MAX_ATTEMPTS` is also read at job creation.
* While a delivery for a request is waiting, being sent or scheduled for a retry, a replay of the same request is refused
  (`delivery_in_progress`) so duplicates are not queued by accident.
* Replay header overrides need `RELAY_SECRET_KEY` (they are stored encrypted until the job ends).
* The DNS lookup before sending has no timeout of its own; a very slow resolver delays that one delivery.
* The Docker files were written and syntax-checked but not run on the machine where Phase 7 was developed (no Docker daemon
  there): please run `docker compose up -d --build` once and report any problem.
* Still not built: analytics, cloud deployment. (Authentication, HMAC verification and SSRF protection arrived in Phase 8.)

---

## Accounts and security (Phase 8)

Until Phase 7 anybody who could reach the API could read and change everything. Phase 8 adds accounts, makes every hook
belong to one user, verifies webhook signatures, closes the SSRF gaps, limits request rates and reviews what could leak.
Read "Security limitations" at the end before putting HookLens anywhere other people can reach.

### What you must do after updating (Windows PowerShell)

```powershell
# 1. Install the three new libraries (argon2-cffi, PyJWT, email-validator)
pip install -r requirements.txt

# 2. Create a signing key for the login tokens and put it in .env as AUTH_SECRET_KEY=<the printed value>
python -c "import secrets; print(secrets.token_urlsafe(48))"

# 3. Update the database (migration e8a3c6d10b52: users, hook owner, signing secret, rate limit counters)
alembic upgrade head

# 4. Restart the API and the worker, open the dashboard and click "Create one" to register (since Phase 9 you then confirm the emailed link).
#    The API refuses to start without AUTH_SECRET_KEY.

# 5. Hooks you created before Phase 8 have no owner and are invisible. Give them to your new account:
python -m app.claim_legacy_hooks --email you@example.com
```

Open the dashboard and the API with the **same host name**: `http://localhost:5173` with `http://localhost:8000`
(or both `127.0.0.1`). Browsers treat `localhost` and `127.0.0.1` as different sites and will not keep the login cookie
across them. The dashboard now picks `http://<the page's host name>:8000` by itself unless you set `VITE_API_BASE_URL`.

### How a user signs in (the auth flow)

> **Phase 9 replaced the token and the cookie lifetime described in this section.** Registration no longer signs you in
> (you confirm your email first), the cookie holds a server-side session id instead of a JWT, and the login lasts 10 days of
> inactivity instead of 60 minutes. See "Database GUI, email verification, Google sign-in and persistent login (Phase 9)".

1. `POST /api/auth/login` (`{"email", "password"}`) checks the input and, on success, answers with the user (`id`, `email`,
   ...; never a hash) **and a `Set-Cookie`** holding the session id. (`POST /api/auth/register` creates the account; since Phase 9 it does not sign in.)
2. The browser sends that cookie with every later request. `GET /api/auth/me` says who you are.
3. `POST /api/auth/logout` revokes the session on the server and deletes the cookie.
4. When the session expires from inactivity or the account is disabled, API calls return `401`.
   The dashboard then returns to the login page with a notice and brings you back to the page you were on.

**Passwords.** Hashed with **Argon2id** (`argon2-cffi`, its default parameters; no hand-written cryptography), with a
random salt per password. A hash is upgraded automatically at the next login if the parameters are ever raised. 10 to 128
characters; not only spaces; not equal to the email. Only the length is checked: long passphrases are stronger than rules
about symbols. Plain passwords are never stored, logged or returned, and validation errors do not echo them.

**Emails** are stored lower-case and are unique. A duplicate registration gets `409` ("An account with this email already
exists"). That tells a stranger the address is registered; the alternative (a vague answer plus a confirmation email) needs
an email service. Phase 9 added one (for verification links), but the clear `409` was kept; registration is rate limited.

**Login errors.** Unknown email, wrong password and disabled account all give the same `401 Incorrect email or password`,
and a password check is done even for unknown emails, so the response time does not reveal which emails exist.

**Session (Phase 9).** A random value, stored hashed in `auth_sessions` (the Phase 8 JWT is gone). The user is looked up on
**every** request, so a deleted or disabled account stops working immediately.

#### Cookie or bearer token? Why a cookie

| | HttpOnly cookie (used) | Bearer token in `localStorage` |
|---|---|---|
| Can JavaScript read it? | **No.** An XSS bug cannot copy the login. | Yes. Any XSS bug (or a malicious npm package) can steal it. |
| Sent automatically? | Yes, so **CSRF** must be handled. | No, so no CSRF. |
| In a URL? | Never. | Not by design, but easy to do wrongly. |

The cookie is `HttpOnly`, `SameSite=Lax` (`AUTH_COOKIE_SAMESITE=strict` is possible, `none` is not offered), `Path=/`, with
a `Max-Age` of the idle limit plus one day (renewed while the session is used) and no `Domain`. With `AUTH_COOKIE_SECURE=true` (use it behind HTTPS) it is also
`Secure` and gets the `__Host-` name prefix, which browsers only accept when those conditions hold.

**CSRF.** Because browsers attach cookies to requests that *other* sites trigger, every `POST`, `PUT`, `PATCH` and
`DELETE` under `/api/` must carry the header `X-Requested-By: hooklens`, otherwise the API answers `403`. A page on another
site cannot add a custom header without a CORS preflight, which the API refuses for origins not in `CORS_ORIGINS`.
`SameSite=Lax` is a second layer. The dashboard (Axios) and Swagger UI send the header automatically; for `curl` or
PowerShell add it yourself (below). `/hook/...` is not affected: webhook senders are not browsers.

**CORS.** Credentials are allowed only for the origins listed in `CORS_ORIGINS` (never `*`), and only the headers
`Content-Type` and `X-Requested-By`. An origin you add there can act as a signed-in user, so list only your own dashboards.

**Dashboard.** `AuthProvider` asks `GET /api/auth/me` when the app starts. `ProtectedRoute` renders nothing private (and
makes no data request) until that succeeds. Unauthenticated visitors are redirected to `/login`; after signing in they return
to the page they asked for (only paths inside the app are accepted, never a full URL: no open redirect). An Axios interceptor
treats a `401` from any data request as "session ended", clears the user and shows the login page, but ignores `401` from the
login/`me` calls so there are no redirect loops. Nothing is kept in `localStorage` or `sessionStorage`. This is user-interface
behaviour only: **the server checks the cookie and ownership on every route.**

#### Using the API from PowerShell or curl

```powershell
$h = @{ "X-Requested-By" = "hooklens" }
$body = '{"email":"you@example.com","password":"correct horse battery"}'

# Log in once; the cookie is kept in $session
Invoke-RestMethod -Method Post -Uri http://localhost:8000/api/auth/login -Headers $h `
  -ContentType "application/json" -Body $body -SessionVariable session

# Then pass -WebSession $session (and the header for POST/PATCH/PUT/DELETE)
Invoke-RestMethod -Uri http://localhost:8000/api/hooks -WebSession $session
Invoke-RestMethod -Method Post -Uri http://localhost:8000/api/hooks -Headers $h -WebSession $session `
  -ContentType "application/json" -Body '{"name":"test"}'
```

```powershell
curl.exe -c cookies.txt -H "X-Requested-By: hooklens" -H "Content-Type: application/json" `
  -d '{"email":"you@example.com","password":"correct horse battery"}' http://localhost:8000/api/auth/login
curl.exe -b cookies.txt http://localhost:8000/api/hooks
```

All the PowerShell examples in the older sections of this README need this login step now. In Swagger UI (`/docs`)
call `POST /api/auth/register` (then open the emailed link, or `POST /api/auth/verify-email` with its token) and `/login` first; the browser keeps the cookie and the `X-Requested-By` field is pre-filled.

### Who may see what (ownership)

Every hook belongs to the user who created it (`hooks.user_id`). A signed-in user can list, read, update and delete **only
their own** hooks, and read captures, delivery attempts and jobs, preview and run replays **only of their own hooks**. The lists
`/api/captures`, `/api/jobs` and `/api/jobs/summary` contain only the caller's data, also when a `hook_id` of somebody else
is passed.

* No cookie (or an invalid or expired one) gives `401`.
* A hook, capture or job of **another user gives `404`, exactly like one that does not exist** (same body). A `403` would
  confirm that the id exists. One dependency, `get_owned_hook`, does this check and every nested route uses it. A capture is
  always looked up *through* its hook, so a capture id of another hook is a `404` too.
* The owner is set by the server; a client cannot choose it (`user_id` is not accepted or returned).
* `DELETE` of a user (not offered by the API) removes their hooks (`ON DELETE CASCADE`).

**Hooks that existed before Phase 8.** The migration cannot know who owns them, and giving them to "the first person who
registers" would let a stranger take them on a shared server. So they keep `user_id = NULL`: they still **receive and relay
webhooks** (existing integrations keep working), but no account can see them. Claim them once, after registering:

```powershell
python -m app.claim_legacy_hooks --email you@example.com
```

It only assigns hooks that have no owner, never takes one from another user, and does nothing if the email is not registered.

### Webhook signatures (HMAC-SHA256)

A hook can require that every request is signed. Turn it on in the dashboard (hook page, **Signature check**) or through the API.

**Format.** The sender computes

```text
signature = HMAC-SHA256(key = signing secret, message = the exact raw request body)
```

and sends it as lower-case (upper-case is also accepted) hexadecimal in one header:

```text
X-HookLens-Signature: sha256=<64 hexadecimal characters>
```

This is **HookLens's own format**. It is not the Stripe, GitHub or Shopify format (they sign different strings with different
headers), and no compatibility with any provider is claimed. A provider that cannot be configured to send this header
cannot be verified by this feature.

```powershell
# PowerShell: sign and send
$secret = "whsec_..."            # shown once when you create it
$body   = '{"event":"paid"}'
$hmac   = New-Object System.Security.Cryptography.HMACSHA256
$hmac.Key = [Text.Encoding]::UTF8.GetBytes($secret)
$hex = -join ($hmac.ComputeHash([Text.Encoding]::UTF8.GetBytes($body)) | ForEach-Object { $_.ToString("x2") })
Invoke-RestMethod -Method Post -Uri "http://localhost:8000/hook/<token>" -ContentType "application/json" `
  -Headers @{ "X-HookLens-Signature" = "sha256=$hex" } -Body $body
```

```python
# Python
import hashlib, hmac, requests
secret, body = b"whsec_...", b'{"event":"paid"}'
signature = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
requests.post("http://localhost:8000/hook/<token>", data=body, headers={"X-HookLens-Signature": signature})
```

**Rules.**

* The HMAC is computed over the **raw bytes** received, never over parsed or re-encoded JSON (re-formatting the JSON changes
  the signature, which is correct). Comparison uses `hmac.compare_digest` (constant time).
* Rejections are `401` with `{"detail": ..., "code": "signature_missing" | "signature_malformed" | "signature_invalid"}`. A
  request must have exactly one signature header. **A rejected request is not saved and nothing is relayed.**
* **Fail closed.** If a hook requires signatures but its secret cannot be decrypted (no `RELAY_SECRET_KEY`, or the key was
  changed), the answer is `503`, never "accepted unchecked".
* Configurable per hook: off by default; a hook without a secret cannot require signatures (`409 no_signing_secret`).
* `PUT /api/hooks/{id}/signing-secret` creates a secret (`whsec_` plus 256 random bits) and **returns it once**; calling it
  again **rotates**: the old secret stops working at once, so update the sender first or turn the check off for a moment. You
  can send `{"secret": "..."}` (16-256 characters) to use your own. `DELETE` removes the secret and turns the check off.
  `PATCH /api/hooks/{id}` with `{"signature_required": true}` turns verification on or off.
* The secret is stored **encrypted** (Fernet, with `RELAY_SECRET_KEY`), is never returned again (hook objects only show
  `has_signing_secret` and `signature_required`), and is not logged. Without `RELAY_SECRET_KEY` the API refuses to store one (`409`).

**Not covered:** the signature has no timestamp, so someone who captures one valid signed request could send it again
(they still need the secret hook URL). HookLens does not add a time window because that needs a second signed header both
sides must agree on. It also verifies *who sent* a request, not that the sender is honest.

### SSRF protection for relay and replay

SSRF means making HookLens call something internal (`http://localhost:5432`, `http://10.0.0.5/`, the cloud metadata address
`http://169.254.169.254/` that hands out credentials). Users choose relay URLs, so they are treated as hostile.

Layers, from friendly to authoritative:

1. **When a hook is saved** (`422` on `relay_url`): only `http`/`https`; no `user:password@` in the URL; no `localhost`,
   `*.localhost`, `*.local`, `*.internal`; no literal address in a blocked range.
2. **Just before sending:** the host name is resolved and *every* address must be allowed. A name that answers with both a
   public and a private address is refused as a whole. This is only an early, readable failure.
3. **The connection itself (the real protection, `services/safe_transport.py`).** A plain "check the URL, then let the HTTP
   client connect" has two DNS lookups, so a DNS server controlled by the attacker can answer the check with a public address and
   the connection with `127.0.0.1` (**DNS rebinding**, a time-of-check/time-of-use race). HookLens's transport resolves **once**,
   checks every address, and **connects to that very IP address**, never to the name again. HTTPS still verifies the
   certificate against the original host name (SNI and certificate checks are unchanged).
4. **Redirects are never followed** (so there is no redirect-based bypass; a `3xx` is recorded as a failed attempt), and
   `HTTP_PROXY`/`HTTPS_PROXY` settings are ignored (a proxy would resolve names itself).

Blocked: loopback (`127/8`, `::1`), private (`10/8`, `172.16/12`, `192.168/16`, `fc00::/7`), link-local (`169.254/16`, which
contains the AWS/GCP/Azure metadata address, and `fe80::/10`), shared address space `100.64/10` (Alibaba metadata is
`100.100.100.200`), unspecified, multicast and reserved/documentation ranges, and IPv6 forms that *wrap* an IPv4 address
(`::ffff:127.0.0.1`, NAT64 `64:ff9b::/96`, 6to4 `2002::/16`, Teredo). Allowed means "a globally routable unicast address".

This applies to the first delivery, to automatic retries and to replays, because all of them are sent by the worker through
the same function. **`RELAY_ALLOW_PRIVATE_DESTINATIONS=true` switches all of it off** (it exists so you can relay to
`tools/relay_receiver.py` on your own machine) and the API logs a warning at startup. Never enable it on a server other people can use.

Not covered: there is no allow-list of host names and no limit on **ports** (a public host's port 22 or 6379 can be targeted);
DNS answers are not pinned between *retries* (each attempt resolves and checks again, which is the safe choice); and a
destination you legitimately allow can of course still misbehave.

### Rate limits

Too many requests get `429 Too Many Requests` with a `Retry-After` header (seconds) and `{"detail", "retry_after"}`.

| What | Default (`requests/seconds`) | Counted per | Setting |
|---|---|---|---|
| Login | 20/300 and 5/900 | client address, and **email** (so one account cannot be guessed from many addresses) | `RATE_LIMIT_LOGIN_IP`, `RATE_LIMIT_LOGIN_EMAIL` |
| Registration | 5/3600 | client address | `RATE_LIMIT_REGISTER_IP` |
| Resend verification | 3/3600 and 10/3600 | email, and client address | `RATE_LIMIT_RESEND_EMAIL`, `RATE_LIMIT_RESEND_IP` |
| Verify email | 30/300 | client address | `RATE_LIMIT_VERIFY_IP` |
| Google sign-in | 30/300 | client address | `RATE_LIMIT_GOOGLE_IP` |
| Incoming webhooks | 120/60 | hook | `RATE_LIMIT_WEBHOOK` |
| Replay | 10/60 | user | `RATE_LIMIT_REPLAY` |
| Creating, changing, deleting hooks; signing secrets | 30/60 | user | `RATE_LIMIT_SENSITIVE` |

`RATE_LIMIT_ENABLED=false` turns everything off.

**Where the counters live: PostgreSQL**, in the table `rate_limit_counters`, updated with one atomic
`INSERT ... ON CONFLICT DO UPDATE ... RETURNING`. An in-memory counter is wrong as soon as the API runs as several processes
(`uvicorn --workers 4`, several containers): each process would have its own allowance, so the real limit would be N times
higher, and a restart would reset it. Every process shares the database, so they share the counters, and no new service (Redis)
is needed. The cost is one small write per limited request; at much higher traffic move the counters to Redis.

Things to know:

* It is a **fixed window**: a client can use the whole allowance at the end of one window and again at the start of the
  next (up to twice the limit in a short burst). That is fine for abuse protection, not for billing.
* Webhook counting happens **after** the hook is found, so random token guesses create no counters (they just get `404`) and
  cannot fill the table. Counter keys contain a hash of the token or email, never the value itself. Old windows are removed
  automatically.
* **Client address behind a proxy.** By default the address is the TCP peer. Behind a reverse proxy that is the proxy's
  address, so all users share one allowance: set `TRUSTED_PROXY_HOPS=1` (the number of proxies in front of the API that append
  to `X-Forwarded-For`). HookLens then uses the entry that the *last trusted proxy added*, counted from the right, which a
  client cannot forge. Leave it `0` when no proxy is in front: otherwise anyone could invent the header and dodge the limit.
* A refused request still counts (the counter is committed in its own short transaction).
* The webhook limit protects the database and the worker queue; a sender over the limit receives `429` and should retry later.

### Secrets and sensitive information (review)

| Item | How it is handled |
|---|---|
| Passwords | Argon2id hash only; never logged or returned; not echoed in validation errors |
| Session cookie | Random id in an HttpOnly cookie, stored only as a SHA-256 hash; not in URLs, bodies, logs or browser storage. Revoked on logout (Phase 9) |
| Verification link, Google client secret, SMTP password | Link token stored hashed and never logged; the secrets live in `.env` only and are never sent to the browser or logged |
| `AUTH_SECRET_KEY` | Environment only; no default; the API refuses to start without it (min. 32 characters) |
| Signing secrets | Encrypted at rest with `RELAY_SECRET_KEY` (Fernet); shown once; never returned or logged |
| `Authorization`, `Cookie`, API-key headers of captured requests | Replaced by `[REDACTED]` in the stored capture; real values exist only Fernet-encrypted in `captures.relay_secrets` so they can be relayed/replayed |
| HookLens's own session cookie | Removed from a captured request's `Cookie` header (a browser signed in to the dashboard sends it to hook URLs on the same host) so it is never stored or forwarded; other cookies are kept |
| Webhook tokens | Secret URLs: shortened in tables, masked in the access log, hashed for rate limit keys |
| Database credentials | `.env` only (git-ignored); never in responses or error messages |
| Error responses | Unexpected errors give `500 {"detail": "Internal server error"}` (the type, method and path are logged, not the message); validation errors do not include the submitted values |
| Logs | No passwords, tokens, signing secrets, header values, request bodies or destination URLs. httpx/httpcore info logging (which prints URLs) is silenced in the worker |

**Encryption at rest.** `RELAY_SECRET_KEY` (a Fernet key: AES-128-CBC plus HMAC-SHA256, authenticated) is an application key kept
**outside the database**, so a leaked database dump alone does not reveal the secrets. Keep a copy of the key somewhere safe: if it
is lost the stored secrets cannot be recovered (signing secrets would need to be rotated, replays of captures with secret headers
lose those headers). Rotating `RELAY_SECRET_KEY` is not automated. No key is hardcoded anywhere.

### Other protections

* **Headers on every response:** `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`
  (webhook URLs hold a secret), `Permissions-Policy`, a Content-Security-Policy of `default-src 'none'; frame-ancestors 'none'`
  (not on `/docs` and `/redoc`, which load scripts from a CDN), `Cache-Control: no-store` on `/api/`, and
  `Strict-Transport-Security` only when `ENABLE_HSTS=true` (HTTPS only: browsers remember it).
  The Docker dashboard image (nginx) sends security headers and a CSP that allows only its own files and the API origin.
* **Size limits:** JSON bodies on `/api/` are limited to `API_MAX_BODY_BYTES` (64 KiB, `413`; counted while streaming, so a
  missing or false `Content-Length` does not help); webhooks keep `MAX_BODY_BYTES`.
* **Input validation:** Pydantic schemas with length limits on every field, unknown fields rejected, ids bounded to the
  PostgreSQL integer range, URL and email checks.
* **SQL injection:** all queries use SQLAlchemy/SQLModel with bound parameters; no SQL is built from user input.
* **Access control on every endpoint:** a test fails if any `/api` route other than register, login and logout answers an
  anonymous caller with anything but `401`.
* **Dependencies:** pinned in `requirements.txt` and `package.json`. See the verification note in the delivery message for
  whether a vulnerability audit (`pip-audit`, `npm audit`) could be run; re-run them regularly yourself.

### Security limitations (read these)

* A stolen session cookie works until it is revoked (logout, "sign out everywhere", disabling the account) or expires: 10 days
  after its last use, 30 days at most. Make cookies `Secure` behind HTTPS and treat `.env` and the database as secrets.
* **No password reset, MFA or account lockout** (only rate limits). Anyone can register, so on a public server decide whether
  you want open registration. Email ownership is proved by a link (Phase 9), but only existing accounts created before Phase 9 are trusted without it.
* Registration reveals whether an email is taken (`409`), as explained above.
* HMAC signatures have no timestamp (replay of a captured signed request is possible); the format is HookLens's own.
* SSRF: no host allow-list and no port restrictions; `RELAY_ALLOW_PRIVATE_DESTINATIONS=true` disables the protection.
* Rate limits are fixed windows, and are only as accurate as the client address (see `TRUSTED_PROXY_HOPS`).
* Captured request bodies are stored unencrypted (only secret *headers* are encrypted), so do not point a hook at traffic
  that carries secrets in its body unless you accept that.
* `RELAY_SECRET_KEY` and `AUTH_SECRET_KEY` rotation is manual; losing the first loses the stored secrets.
* The ASGI server (uvicorn) speaks plain HTTP: terminate TLS in front of it and set `AUTH_COOKIE_SECURE=true` and `ENABLE_HSTS=true`.
* Nothing here has had an external security review or penetration test. The automated tests show that the behaviour described
  above works in the tested cases; they are not a guarantee that no vulnerability exists.

---

## Database GUI, email verification, Google sign-in and persistent login (Phase 9)

Phase 9 adds four things to the existing app without rewriting it: a database GUI (pgAdmin), email verification,
"Continue with Google", and a login that survives closing the browser and expires only after days of **inactivity**.
It replaces parts of the Phase 8 login (the signed token in a cookie is gone; see "What changed in the login" below).

### What you must do after updating (Windows PowerShell)

```powershell
# 1. Dependencies (httpx is now also used by the API; the cryptography package verifies Google's signatures)
pip install -r requirements.txt

# 2. Update the database (migration f1b4d7a92c60: sessions, email verification, Google columns). Your users are kept.
alembic upgrade head

# 3. Edit .env: delete the line ACCESS_TOKEN_MINUTES=60 if you have it (it no longer exists), and add what you need
#    from .env.example. Development works with the defaults: the verification link is PRINTED in the API terminal
#    (EMAIL_BACKEND=console). Without a real mail setup (below) nobody else receives email.
#    Nothing else is required: Google sign-in and pgAdmin are optional.

# 4. Restart the API and the worker, and update the dashboard
cd frontend; npm install; cd ..
```

**Everybody has to sign in once more**: the old login cookies stop working because logins are now server-side sessions.
Existing accounts keep their password and work immediately (see "Existing users" below).

### Persistent login with sliding expiration

* Signing in creates a **server-side session**: a row in `auth_sessions` and a cookie holding a random 256-bit value. Only a
  **SHA-256 hash** of that value is stored, so a copy of the database cannot be used to sign in.
* The cookie is `HttpOnly`, `SameSite=Lax` (or `strict`), `Path=/`, `Secure` + `__Host-` name when `AUTH_COOKIE_SECURE=true`.
  It is a *persistent* cookie (it has a `Max-Age`), so it survives a page refresh and closing and reopening the browser.
* **Sliding expiration.** Each session has an idle deadline, `SESSION_IDLE_DAYS` (default **10**) after the last
  authenticated request. Every request that is authenticated by the cookie (loading the dashboard, creating a hook, ...)
  pushes the deadline 10 days forward and the API sends the cookie again with a fresh `Max-Age`.
  The decision is made by the **server's clock**; there is no timer in the browser. An open tab that does nothing does not
  extend anything: the dashboard makes no background requests.
* **Write throttle.** The deadline is written to the database at most once per `SESSION_TOUCH_MINUTES` (default 5) per
  session, so a busy page does not cause a write per request. The cost is that "10 days" can be up to 5 minutes short.
* **Absolute limit.** A session never lasts longer than `SESSION_ABSOLUTE_DAYS` (default 30) from sign-in, however active
  the user is (a stolen cookie cannot be kept alive for ever). After that the person signs in again.
* **Expired.** After 10 days without an authenticated request the server answers `401` with
  `{"detail": "Your session has expired. Please log in again.", "code": "session_expired"}`, deletes the cookie, and the
  dashboard shows that message on the login page. The cookie lives one day longer than the idle limit so the server can say
  "expired" (instead of the browser silently dropping it, which would look like "never signed in").
* **Signing in again** always creates a brand-new session with a new random cookie value (no old value is reused, so
  session fixation is impossible). Expired and revoked sessions are refused by every protected route, including webhook-owner
  routes such as replay.
* **Logout** (`POST /api/auth/logout`) marks the session as revoked **in the database**; a copied cookie stops working at
  once. `POST /api/auth/logout-all` revokes every session of the user (all browsers and devices).
* **Several browsers.** Each browser has its own session; one signing out or expiring does not affect the others. At most
  `MAX_SESSIONS_PER_USER` (default 10) stay valid; the oldest is revoked when an 11th is created.
* A disabled or deleted user is refused on the next request even with a valid session.
* Old rows (expired or revoked more than 7 days ago) are deleted opportunistically while the API runs.

| Setting | Default | Meaning |
|---|---|---|
| `SESSION_IDLE_DAYS` | `10` | Days of inactivity after which the session expires (the sliding window) |
| `SESSION_ABSOLUTE_DAYS` | `30` | Longest life of any session |
| `SESSION_TOUCH_MINUTES` | `5` | The deadline is rewritten at most this often |
| `MAX_SESSIONS_PER_USER` | `10` | Signed-in browsers per account |

Sessions are checked with a single indexed lookup by token hash. The expiry update is a conditional `UPDATE ... WHERE
revoked_at IS NULL AND expires_at > now`, so a session that was logged out or expired in the meantime cannot be revived by a
concurrent request.

### What changed in the login (and what stayed)

| Phase 8 | Now |
|---|---|
| JWT in the cookie, 60 minutes, `ACCESS_TOKEN_MINUTES` | Opaque random session id, server-side, 10 days idle (sliding) |
| Logout only deleted the cookie (token valid until it expired) | Logout revokes the session on the server; "sign out everywhere" exists |
| Registration signed you in | Registration sends a link; you can sign in after confirming it |
| Email and password only | Email and password, or Google |

Unchanged: Argon2id passwords, CSRF header, CORS, ownership checks, rate limiting, HMAC, SSRF protection. `AUTH_SECRET_KEY`
is still required: it now signs the short-lived Google sign-in cookie (state, nonce and PKCE verifier).

### Email verification

1. `POST /api/auth/register` creates the account as **unverified** and answers `201 {"email", "verification_required": true}`.
   It does **not** sign anyone in. Before that, the address is checked for syntax and, with `EMAIL_CHECK_DELIVERABILITY=true`
   (default), the domain is looked up in DNS: made-up domains such as `abc@no-such-domain-xyz.com` are rejected with a field error.
   That proves the *domain can receive mail*, not that the *person owns the address*. Only the link proves that.
2. An email with a link `FRONTEND_BASE_URL/verify-email?token=...` is sent in the background. The token is 256 random bits,
   **single use**, valid `EMAIL_VERIFICATION_HOURS` (24), stored only as a hash, and a newer link replaces older unused ones.
3. The link opens the dashboard page `/verify-email`, which sends the token to `POST /api/auth/verify-email` (a POST, so link
   scanners that fetch URLs cannot use the token up). Success marks `email_verified = true` and `email_verified_at`.
   Opening a used link again is harmless; an expired or invalid one shows a form to request a new link.
4. `POST /api/auth/login` with the **correct password** for an unverified account answers `403` with
   `code: "email_not_verified"` and the dashboard offers "Send a new link". A **wrong** password still gets the usual
   `401 Incorrect email or password`, so the 403 does not reveal that an account exists to someone who does not know the password.
5. `POST /api/auth/resend-verification {"email"}` always answers `202` with the same text, whether or not the address has an
   account (no enumeration), and only sends mail to unverified password accounts. It is rate limited per address and per client.

Duplicate accounts: emails are unique (lower-cased), a second registration gets `409`, and Google sign-in finds the existing account instead of creating another.

**Sending real email.** In development `EMAIL_BACKEND=console` (default) prints the message, **including the link**, in the
API's terminal. Do not use it where logs are shared. For real mail use `EMAIL_BACKEND=smtp`:

```text
EMAIL_BACKEND=smtp
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_USERNAME=...
SMTP_PASSWORD=...        # in .env only, never in git
SMTP_STARTTLS=true       # the server certificate is verified
EMAIL_FROM=HookLens <no-reply@your-domain.com>
```

With a provider such as your mail host, Brevo, Mailgun, SES or a Gmail app password the same five values apply (Gmail: host
`smtp.gmail.com`, port 587, an *app password*). Sending errors are logged (backend and error type only, never the address or link)
and never break the request; the person can press "Send a new link". To read emails locally without any account, start Mailpit:

```powershell
docker compose --profile mail up -d mailpit
# .env: EMAIL_BACKEND=smtp  SMTP_HOST=localhost  SMTP_PORT=1025  SMTP_STARTTLS=false
# Inbox: http://localhost:8025   (restart the API after changing .env)
```

**Not built:** password reset, changing the email address, and one-time-code (OTP) verification (links only).

### Sign in with Google

Flow (OpenID Connect, *authorization code* with **PKCE**):

1. "Continue with Google" is a normal link to `GET /api/auth/google/login`. The API creates a random `state`, `nonce` and PKCE
   `code_verifier`, keeps them in a signed, HttpOnly, 10-minute cookie, and redirects the browser to Google.
2. The person picks their account **on Google's page**. HookLens never sees a Google password and does not store one.
3. Google redirects to `GET /api/auth/google/callback?code=...&state=...`. The API checks `state` against the cookie (defeats
   login CSRF), exchanges the code **server-to-server** with the client secret and the PKCE verifier, and verifies the ID token
   with Google's public keys: signature (RS256), issuer, audience = your client id, expiry and `nonce`. It also requires
   `email_verified = true`.
4. Account rules (`sign_in_with_google`):
   * A user with this Google `sub` exists: sign in (the `sub`, not the email, is the identity, so a changed Google email does not make a second account).
   * Else a user with this email exists: **link** the Google account to it (`google_id` stored). If that password account had
     been *verified* (or was an existing, pre-Phase-9 account) it **keeps its password**; if its email was **never verified**, its
     password is **removed**: someone could have registered the victim's address with their own password in advance, and must not
     keep access after the real owner signs in with Google.
   * Else create a new account: `auth_provider = google`, no password, verified.
   * The email already belongs to a *different* Google account: refused (`account_conflict`). A disabled account is refused.
5. The browser is redirected to the dashboard with the normal session cookie, or to `/login?error=<reason>` (cancelled, failed,
   unverified Google email, disabled, conflict). All redirect targets are built from `FRONTEND_BASE_URL`, never from the request.

The button appears only when `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` are both set (`GET /api/auth/providers`). A
Google-only account cannot sign in with a password (the login answer is the same `401` as for a wrong password).

#### Google Cloud Console setup (step by step)

1. Open <https://console.cloud.google.com/> and create a project (for example "HookLens") or pick one.
2. **APIs & Services → OAuth consent screen** (newer consoles call it **Google Auth Platform → Branding / Audience**).
   User type **External**. Fill in app name, support email and developer contact email. Scopes: `openid`, `email`, `profile`
   (these are non-sensitive, no Google review needed). While the app is in **Testing**, add your Gmail address(es) under **Test users**;
   only they can sign in. To let anyone sign in, choose **Publish app** (non-sensitive scopes do not need verification).
3. **APIs & Services → Credentials → Create credentials → OAuth client ID** (or **Google Auth Platform → Clients → Create client**).
   Application type: **Web application**.
4. **Authorized JavaScript origins** (optional for this server-side flow, harmless): `http://localhost:5173`.
5. **Authorized redirect URIs** (required, must match **exactly**, including `http`/`https`, port and path):
   `http://localhost:8000/api/auth/google/callback`
   For production add `https://api.your-domain.com/api/auth/google/callback` and set `PUBLIC_BASE_URL` (or `GOOGLE_REDIRECT_URI`) to match.
6. Click **Create**, then copy the **Client ID** and **Client secret**.
7. Put them in `.env` (never in git, never in the frontend):

   ```text
   GOOGLE_CLIENT_ID=1234567890-abc.apps.googleusercontent.com
   GOOGLE_CLIENT_SECRET=GOCSPX-...
   FRONTEND_BASE_URL=http://localhost:5173
   # GOOGLE_REDIRECT_URI=http://localhost:8000/api/auth/google/callback   (default: PUBLIC_BASE_URL + /api/auth/google/callback)
   ```

8. Restart the API. Open `http://localhost:5173/login` (use `localhost` for both the dashboard and the API) and the
   **Continue with Google** button appears. Typical errors: `redirect_uri_mismatch` (step 5 differs from `GOOGLE_REDIRECT_URI`
   character for character), `access_denied` / "app not verified" (your account is not in **Test users**).

### Existing users

The migration keeps every user and password hash exactly as they were and marks existing accounts `email_verified = true`
with `email_verified_at = NULL`: they were trusted before verification existed, and locking everybody out until they click a
link would be worse. `email_verified_at IS NULL` records "never proven". New accounts start unverified. Nothing is deleted
or recreated. Downgrading (`alembic downgrade e8a3c6d10b52`) removes the new tables and columns and **deletes users who have
no password** (Google-only accounts cannot exist in the old schema, and their hooks go with them), so back up first.

New columns on `users`: `password_hash` (now nullable), `auth_provider` (`password` | `google`), `google_id` (unique),
`email_verified`, `email_verified_at`, `full_name`. New tables: `auth_sessions`, `email_verification_tokens` (both reference
`users` with `ON DELETE CASCADE` and store only token hashes). New rate limits: `RATE_LIMIT_RESEND_EMAIL=3/3600`,
`RATE_LIMIT_RESEND_IP=10/3600`, `RATE_LIMIT_VERIFY_IP=30/300`, `RATE_LIMIT_GOOGLE_IP=30/300`.

### Database GUI (pgAdmin 4, DBeaver)

HookLens uses **PostgreSQL 16** in Docker (container `hooklens-db`). Docker publishes its port 5432 on your computer as
**`localhost:5433`** (the `POSTGRES_PORT` in `.env`). That is what a desktop tool on Windows connects to. Nothing about
the database or the Docker setup was changed for this.

**Option A: pgAdmin in Docker (added to `docker-compose.yml`, off by default).**

```powershell
# .env: PGADMIN_DEFAULT_EMAIL=admin@example.com   PGADMIN_DEFAULT_PASSWORD=<a long password>   (these only log you into pgAdmin)
docker compose --profile tools up -d pgadmin
# open http://localhost:5050 and log in with those two values
```

The server **HookLens (Docker)** is already registered (`tools/pgadmin/servers.json`). Click it; pgAdmin asks once for the
database password (`POSTGRES_PASSWORD` from `.env`). Inside Docker, pgAdmin reaches the database as host **`db`**, port
**`5432`** (not 5433). pgAdmin listens on `127.0.0.1` only, so other computers cannot open it.

**Option B: a desktop client (pgAdmin 4 for Windows, DBeaver Community, or the VS Code PostgreSQL extension).** Create a new
PostgreSQL connection:

| Field | Value |
|---|---|
| Host | `localhost` |
| Port | `5433` (your `POSTGRES_PORT`) |
| Database | `hooklens` (your `POSTGRES_DB`) |
| Username | `hooklens_user` (your `POSTGRES_USER`) |
| Password | your `POSTGRES_PASSWORD` |

DBeaver: *Database → New Database Connection → PostgreSQL*, fill the table above, **Test Connection** (it offers to download the
driver the first time). pgAdmin desktop: *Servers → Register → Server*, name it, and use the same values on the *Connection* tab.

**What you can do** (the same in pgAdmin and DBeaver): expand *Databases → hooklens → Schemas → public → Tables* (`users`,
`hooks`, `captures`, `delivery_jobs`, `delivery_attempts`, `auth_sessions`, ...). In pgAdmin, right-click a table → **View/Edit
Data → All Rows** to see and edit rows (type in the grid, then save with F6 / the *Save* button); the table's **Columns**,
**Constraints** (primary and foreign keys) and **Indexes** nodes show its structure. Right-click the database → **ERD Tool**
draws the relationships. **Tools → Query Tool** (Alt+Shift+Q) runs any SQL (`SELECT * FROM users;`, `INSERT`, `UPDATE`,
`DELETE`). In DBeaver, double-click a table for *Properties / Data / ER Diagram* tabs and press Ctrl+] for a SQL editor.

**Careful.** A GUI is full database access. Do not paste anything from `users.password_hash`, `hooks.signing_secret_encrypted`
or `auth_sessions.token_hash` anywhere. Editing rows by hand bypasses all of HookLens's checks; do not do it on data you care
about without a backup. `docker compose --profile tools down` stops pgAdmin; its settings live in the `hooklens_pgadmin` volume.
Also note that `docker-compose.yml` publishes the database port to **all** network interfaces (unchanged since Phase 1). If
your computer is on a network you do not trust, change that line to `"127.0.0.1:${POSTGRES_PORT:-5432}:5432"`.

### Limitations of Phase 9

* Google sign-in was tested only against a **simulated Google** (a local test double with a generated RSA key). The tests prove
  HookLens's side (state, nonce, PKCE, token checks, account linking). Whether your Google Cloud Console is set up correctly can
  only be shown by one real sign-in with your own credentials.
* The SMTP sender and the pgAdmin/Mailpit containers must be tried on your machine with your own mail account and Docker.
* No password reset, no MFA, no OTP codes, no "change email", no list of devices in the dashboard (the API can sign out everywhere).
* The 10-day window is "10 days since the last authenticated request, rounded up to the 5-minute write throttle"; the 30-day
  absolute limit means even a daily user signs in again after 30 days.
* A client that sends requests while the user is away (a script using the same cookie, a browser extension) extends the session.
* The Google client secret and SMTP password live in `.env`; protect that file.

---

## Advanced features and analytics (Phase 9B)

### What you must do after updating (Windows PowerShell)

```powershell
cd D:\Projects\hooklens
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt        # new: tzdata (time zones on Windows)
docker compose up -d db
alembic upgrade head                    # applies a9c3e5b71d24
cd frontend; npm install; cd ..         # new: recharts (the charts)
# restart the API and the worker; the worker now also does the retention cleanup
```

**Migration:** `a9c3e5b71d24_search_analytics_retention` (after `f1b4d7a92c60`). It adds `captures.content_type` and
`captures.event_name` (old rows are filled from their stored headers), the table `retention_runs`, `users.retention_days`,
and three indexes. `alembic downgrade f1b4d7a92c60` reverses it (the two new capture columns and the retention table are
dropped; no capture is deleted).

### Requests page: search and filters

`GET /api/captures` filters in the database (never in React), is paginated (`skip`, `limit` up to 100, total in the
`X-Total-Count` header) and sorted by received time (`sort=received_desc|received_asc`, ties broken by id so pages never
overlap). Only the signed-in user's hooks are searched, always. Filters (all optional, combined with AND):

| Query parameter | Meaning |
|---|---|
| `hook_id` | One of your hooks |
| `method` (repeatable) | HTTP method, letters only: `method=POST&method=PUT` |
| `path` | Part of the path (case-insensitive; `%` and `_` are literal) |
| `ip` | Sender IP, validated; IPv6 spellings are treated as equal |
| `content_type` | Media type, parameters ignored (`application/json; charset=utf-8` matches `application/json`) |
| `event` | Event name (see below) |
| `delivery_status` | `success`, `failed`, `pending`, `retrying`, `processing`, `none` (follows the **newest** delivery of the request) |
| `response_status` | 100-599: some delivery attempt got this answer from the destination |
| `received_from`, `received_to` | ISO date-times (no zone = UTC); from must not be after to |

Invalid values answer `422`. In the dashboard open **Requests** in the sidebar: the filters apply when you press *Search*,
*Reset filters* clears them, sorting applies at once.

**Event names** are stored when the request arrives, only where that is reliable: from well-known headers (`X-GitHub-Event`,
`X-GitLab-Event`, `X-Gitea-Event`, `X-Event-Key`, `X-Shopify-Topic`, `X-WC-Webhook-Event`, `X-Event-Type`, ...) or from a
top-level string field `event_type`, `eventType`, `event_name`, `event` or `type` of a JSON body up to 256 KB. Nothing is guessed
otherwise. **Old requests** (captured before this phase) get an event name only if one of those headers was stored; names that
were only in a JSON body cannot be recovered.

### Dashboard analytics

`GET /api/analytics/overview?start&end&hook_id&timezone` runs a fixed number of PostgreSQL aggregate queries (no capture is
loaded into Python). Default range: last 7 days; at most 366 days. Definitions:

* **Hooks / active hooks**: your hooks today (not limited by the range).
* **Requests in range**: captures received in the range.
* **Deliveries**: delivery jobs created in the range, *delivered* (completed), *failed* (permanently failed), *pending* (waiting, scheduled for retry or being sent).
* **Success rate** = delivered / (delivered + failed). Pending jobs are not counted. With no finished delivery it is **empty (a dash), not 0%**.
* **Requests over time**: hourly buckets for ranges up to 48 hours, daily otherwise, cut in your browser's time zone, empty buckets included as zero.
* **Most active hooks** (top 5), **HTTP method distribution**, **recent failed deliveries** (10, with the destination's answer).

The charts use [Recharts](https://recharts.org) and are loaded only when the Overview opens. Nothing is invented: an empty
account shows empty states.

### Copy cURL

In the request inspector, the **cURL** tab (`GET /api/hooks/{id}/captures/{id}/curl?style=bash|powershell`) builds a command from
the stored method, URL, query string, headers and body.

* Every argument is single-quoted (`'` becomes `'\''` in bash, `''` in PowerShell, which also doubles the typographic quotes). A test runs the bash command with real `curl` against a local server and compares the body byte for byte, for bodies with quotes, `$`, backticks, newlines and Unicode.
* **Redacted headers** (Authorization, cookies, API keys...) were never stored, so they are **not in the command**; their names are listed in the notes. The relay secrets are never part of the export.
* `host`, `content-length` and similar headers that curl sets itself are left out. Binary bodies and bodies over 100 KB are left out, with a note. A body without a captured Content-Type is sent with none.
* PowerShell style uses `curl.exe`, backtick line continuation and writes the body to a temporary file (single-quoted text, or Base64 when it has anything unusual), so the shell never interprets it. Header values containing `"` are skipped with a note.
* The URL uses `PUBLIC_BASE_URL`, so check that it is the address the sender really uses.

### Data retention

Nothing is deleted unless you turn it on: `RETENTION_DAYS=0` (default) means keep forever. Each user can set their own number of
days on the **Settings** page (`GET/PUT /api/retention`), which overrides the server default. The **worker** does the cleanup
(`python -m app.worker`; check about once a minute, run at most every `RETENTION_INTERVAL_MINUTES`).

* Only **captures** older than their owner's period are deleted, with their delivery jobs and attempts (database cascade). Hooks, users and other people's data are never touched.
* A capture is **kept** while any of its deliveries is *pending* (waiting or scheduled for retry) or *processing*, and while any delivery of it was touched inside the period (for example a replay yesterday of an old request). So delivery history is never cut short, and a permanently failed delivery is deleted only together with its capture, after it is old too.
* Batches of `RETENTION_BATCH_SIZE`, each its own short transaction; rows are locked `FOR UPDATE SKIP LOCKED`, so anything in use at that moment is skipped, not waited for. At most `RETENTION_MAX_BATCHES` batches per run; the rest is done next time.
* An advisory lock plus the "last run" check let only one worker clean up at a time.
* Every run is recorded in the table `retention_runs` (counts of deleted captures, attempts and jobs, the number kept because of unfinished deliveries, duration, status; only the exception class on failure). Runs older than 90 days are pruned. Look at it with `SELECT * FROM retention_runs ORDER BY started_at DESC;`. The API shows a user only the time and status of the last run, never counts that include others' data.
* **Deletion is permanent.** Try a small number on test data first.

### Hooks and deliveries

* **Hooks** (`GET /api/hooks?q=&active=&sort=created_desc|created_asc`): search by name (substring, case-insensitive), filter active/inactive, sort by creation date. Every hook has `capture_count`, `last_capture_at` and `relay_status` (`not_configured`, `active`, `paused`), computed for the whole page with **one** grouped query (no N+1). No separate API was added.
* **Deliveries** page: filter by state, see the destination's status code and a response preview (first 200 characters of what is stored), and which ones failed permanently.
* **Manual retry** (`POST /api/jobs/{id}/retry` with `{"confirm": true}`) for a permanently failed delivery. It creates a **new** job of type `manual_retry` to the hook's *current* relay URL; the old job and all its attempts stay untouched. Refused with `409` if the job is not failed (`not_failed`), if a newer delivery of that request exists, which also prevents duplicates (`superseded`), or if the hook is inactive or has no relay URL. The request's row is locked while checking, so two clicks cannot create two jobs. The dashboard asks for confirmation first. As always, delivery is *at least once*: the destination may see the event twice.

### Performance review

Measured with `EXPLAIN ANALYZE` on PostgreSQL 16 in the development sandbox with generated data: 300,000 captures, 150,000 delivery jobs, 50 hooks, 5 users (your machine will differ; these are one-off timings, not a benchmark):

| Query (user with 60,000 captures) | Measured |
|---|---|
| First page, no filter | 0.3 ms (index `ix_captures_received_at_id`) |
| Page 1000 (offset 20,000) | 40 ms: deep pages cost more with offset paging |
| Date range of one hour / event name | 0.1 ms |
| Sender IP / method filter | 18 ms / 71 ms |
| Count of all matches | 28 ms |
| `delivery_status=failed` and `response_status=500`, about 1% of deliveries failed | 14 ms and 17 ms |
| The same, with 20% of deliveries failed (an extreme case) | 620 ms and 165 ms; the count 470 ms |
| Path substring | 117 ms: `ILIKE '%x%'` cannot use an ordinary index |
| Hook statistics, one grouped query | 15 ms |
| Analytics: the six aggregate queries | 24-48 ms each, about 190 ms together for a 7-day range |

Indexes added: `ix_captures_received_at_id` (default ordering), `ix_delivery_jobs_capture_id_id` (replaces the plain `capture_id` index; finds a capture's newest job) and `ix_delivery_jobs_created_at` (analytics ranges). No cache was added: the numbers above do not justify one. Tests assert that search, hook listing and analytics run a **constant number of SQL statements** whatever the amount of data. In React, the charting library is split into its own file and loaded only on the Overview.

### Limitations of Phase 9B

* Path search is a substring search without a trigram index; very large tables make it slower.
* `delivery_status` and `response_status` filters get slower as the number of matching jobs grows.
* Offset pagination: very deep pages are slower, and rows added while you page can shift pages.
* Event names of old requests: see above.
* The PowerShell export was **not executed** here (no PowerShell in the test environment); the bash export was run with real curl. Try the PowerShell command once on your machine.
* There is no per-run retention history screen, no scheduled export before deletion and no "undo".

---

## Tests

```powershell
pytest                      # backend (from the project folder, virtual environment active)
cd frontend; npm test       # frontend
```

The API tests need PostgreSQL running (`docker compose up -d db`). They use a **separate database** named
`<POSTGRES_DB>_test` (for example `hooklens_test`), created automatically from your `.env` credentials.

- Your development database is never touched. The tests refuse to run against any database whose name does not end in `_test`.
- The test database is rebuilt from scratch with the **real Alembic migrations** on every run, and one test fails if
  the models and migrations disagree.
- Phase 9 tests: `tests/test_sessions.py` (sliding expiry, throttle, absolute limit, logout, 11-day inactivity; time is moved by
  shifting the session timestamps in the test database), `tests/test_email_verification.py`, `tests/test_google_auth.py` (a
  simulated Google: no real request is made) and the migration tests in `tests/test_migrations.py`. The full run takes about 2.5 minutes.
- Phase 9B tests: `tests/test_capture_search.py` (filters, sorting, pagination, ownership, event names), `tests/test_analytics.py`,
  `tests/test_curl_export.py` (escaping, redaction, real curl), `tests/test_retention.py`, `tests/test_job_retry_and_hook_stats.py`
  and a migration test that downgrades, inserts an old-style row and upgrades again. Frontend: the new page and component tests.

## Useful commands

```powershell
docker compose ps                 # check the database container
docker compose down               # stop (data is kept in the volume)
docker compose down -v            # stop AND delete all data
alembic current                   # show the applied migration
alembic revision --autogenerate -m "describe change"   # after editing models
alembic downgrade -1              # undo the last migration
```

## Structure

```
app/
  main.py                      app factory, router registration
  core/config.py               settings from environment variables
  core/error_handlers.py       service errors -> HTTP responses (404, 403, 503)
  core/logging_filters.py      masks tokens in uvicorn's access log
  core/time.py                 utc_now() helper
  database/connection.py       engine + get_session dependency
  models/                      User, Hook, Capture, DeliveryJob (the queue), DeliveryAttempt (history), RateLimitCounter
  schemas/hook.py              hook request/response schemas and validation
  schemas/capture.py           webhook response and capture read schemas
  schemas/delivery.py          delivery job / attempt response schemas
  schemas/replay.py            replay preview and replay request schemas
  repositories/                database queries (hook, capture, job, delivery repositories)
  services/hook_service.py     hook rules (token retry, partial update, find active hook)
  services/capture_service.py  header redaction, query normalisation, saving captures
  services/delivery_service.py relay: build the request and send ONE attempt (no database state)
  services/job_processor.py    the worker's steps: claim a job, send, record, retry or fail
  services/retry_policy.py     which failures are retried and how long to wait (pure functions)
  services/job_service.py      job lists and counts for the API
  worker.py                    the worker process: python -m app.worker
  services/replay_service.py   replay: checks, header overrides, queue a "replay" job
  services/relay_security.py   rules for allowed relay destinations (shape, resolved addresses)
  services/safe_transport.py   HTTP transport that resolves once, checks and connects to the checked IP (SSRF)
  services/auth_service.py     register, login, Google account linking; core/security.py = Argon2 + token hashing
  services/session_service.py  server-side sessions with sliding expiry (Phase 9)
  services/verification_service.py  emailed single-use links (Phase 9)
  services/email_service.py    console / SMTP / test mail backends (Phase 9)
  services/google_oauth_service.py  Google authorization code flow with PKCE (Phase 9)
  core/problem.py              errors with a machine-readable code
  services/signature_service.py  HMAC-SHA256 signing and verification of incoming webhooks
  services/rate_limiter.py     PostgreSQL fixed-window counters
  core/middleware.py           CSRF header check, API body limit, security headers
  routers/auth.py              /api/auth/register, verify-email, resend-verification, forgot-password, reset-password, login, logout, logout-all, me, providers, google/login, google/callback
  claim_legacy_hooks.py        python -m app.claim_legacy_hooks (give old hooks an owner)
  core/secret_box.py           encrypts the secret headers kept for forwarding
  routers/health.py            GET /health
  routers/dependencies.py      shared path/session/settings dependencies
  routers/hooks.py             /api/hooks endpoints
  routers/captures.py          /api/hooks/{id}/captures, /api/captures (read side), replay
  routers/jobs.py              /api/jobs, /api/jobs/summary
  routers/webhook.py           /hook/{token} (the catcher) and the size-limited body reader
  templates/ static/           unused (the dashboard is a separate app in frontend/)
alembic/                       migrations
Dockerfile, docker-compose.yml PostgreSQL + migrate + API + worker + dashboard (+ optional pgAdmin and Mailpit profiles)
tools/pgadmin/servers.json     pre-registers the database in the pgAdmin container
tests/
tools/relay_receiver.py        tiny local server for trying relay
frontend/                      React + Vite dashboard (see "Dashboard and capture APIs")
```
