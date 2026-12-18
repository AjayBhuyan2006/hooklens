# HookLens – deployment guide

> **Status:** these are prepared instructions. Nothing was deployed, and the production Compose stack and the Docker images
> were not built or started in the environment where they were written (no access to Docker Hub there). The Compose files were
> only syntax-checked with `docker compose config`. Run the checklist at the end on your own server and fix what you find; the CI
> workflow also builds the images and starts the development stack on GitHub.

## 1. Choosing an approach

| Option | Good for | Trade-offs |
|---|---|---|
| **A. One Linux server + Docker Compose (provided)** | Learning, small/medium use, cheapest, you see everything | You patch the OS, back up the database, and have a single server (no high availability). |
| B. Managed platform (Render, Railway, Fly.io, ...) with managed PostgreSQL | Less server work, built-in HTTPS and backups | Costs more; each platform has its own config (this project ships no platform files); the worker must run as a separate "background worker" service. |
| C. Split hosts (frontend on a static host, API + worker elsewhere, managed database) | Scaling parts independently | More moving parts; cookie/CORS settings need care (see section 7). |

The provided `docker-compose.prod.yml` is option A. The same images work for B and C: API = image default command,
worker = `python -m app.worker`, migration = `alembic upgrade head`. **The three do not need to share a server**, only the same PostgreSQL and the same environment values.

Paid resources/accounts needed for A: a Linux VPS (any provider, 1 vCPU / 2 GB RAM is a reasonable start), a domain name, an SMTP provider (many have free tiers).

## 2. Architecture

```text
Internet ─► :443 Caddy (HTTPS) ─► /api /hook /health /ready ─► api:8000 ─► db:5432 (private)
                               └► everything else ─────────► frontend:8080     ▲
                                                         worker (no port) ──────┘ ──► destinations
```

- Only Caddy publishes ports (80 for the certificate challenge and redirect, 443). **PostgreSQL has no published port.**
- Webhook providers must reach `https://<your domain>/hook/<token>`. That is routed to the API by the proxy.
- Persistent volumes: `hooklens_pgdata` (database), `caddy_data` (certificates).

## 3. Prerequisites

1. Server with Docker Engine and the Compose plugin; firewall allowing only 22 (SSH), 80, 443.
2. DNS record: `hooks.example.com` → the server's IP. It must resolve before first start (Caddy requests a certificate).
3. SMTP account (host, port, user, password). Registration requires email confirmation, so production **needs** it.
4. The project files on the server (git clone, or copy the project folder without `.env`).

## 4. Configure

```bash
cp .env.production.example .env.production
nano .env.production      # fill in every value; see comments in the file
chmod 600 .env.production
```

Generate secrets on the server (examples are in the file): database password, `AUTH_SECRET_KEY`, `RELAY_SECRET_KEY` (Fernet key).
**Back up `RELAY_SECRET_KEY` somewhere safe** (password manager). With `APP_ENV=production` the API and worker refuse to start if
a value is missing or unsafe (http URLs, localhost origins, console email, secure-cookie off, private relay targets allowed, rate limits off, weak database password)
and print every problem at once.

## 5. First start

```bash
C="docker compose -f docker-compose.prod.yml --env-file .env.production"
$C build
$C up -d db
$C run --rm migrate          # applies migrations ONCE (not from every replica)
$C up -d
$C ps                        # api/worker/frontend should become "healthy"
curl -s https://hooks.example.com/ready     # {"status":"ready","database":"ok","schema":"ok"}
```

Then open `https://hooks.example.com`, register, confirm the email, create a hook, and send a test request.

### Updating to a new version

```bash
git pull                     # or copy the new files
$C build
$C run --rm migrate          # migrations first
$C up -d                     # recreates changed containers; the worker finishes its current delivery (grace 40 s)
```

`/ready` returns 503 while the schema is outdated, so a new API version started before its migration is visibly not ready. Keep the
previous image tag (`HOOKLENS_VERSION`) to roll back the code; rolling back a migration is manual (`alembic downgrade <revision>`) and should be tested first. Take a backup before every migration.

## 6. Migrations in production

- One explicit command, run once per release: `$C run --rm migrate`.
- Never run it from several replicas at once. (Alembic would serialise on the version table, but a deliberate single step is clearer and safer.)
- The API/worker do not migrate on start. They only report `/ready` = 503 if the database is behind.

## 7. HTTPS, routing and cookies

HTTPS is mandatory: session cookies are `Secure` + `__Host-` prefixed and the app refuses `http://` public URLs in production.
The provided Caddyfile serves the dashboard and the API on **one hostname** with path routing, which keeps the cookie same-site and needs no extra CORS setup
(`VITE_API_BASE_URL` = the same public URL). If you split hostnames (e.g. `app.example.com` and `api.example.com`), they must share a registrable
domain (same site) for `SameSite=Lax` cookies to work, and the `__Host-` cookie is then valid only for the API host; add the dashboard origin to `CORS_ORIGINS`, set
`PUBLIC_BASE_URL` to the API address, and keep `FRONTEND_BASE_URL` at the dashboard address. Test login carefully if you do this. Behind another proxy or load balancer, set `TRUSTED_PROXY_HOPS` to the real number of proxies, otherwise clients can fake their address for rate limits.

## 8. Workers

`docker compose ... up -d --scale worker=2` runs more workers against the same database; they never take the same job. Workers need outbound internet (destinations) and database access, no inbound port. Give
the worker host an egress policy that blocks your internal networks as a second SSRF layer. Container health is the heartbeat file (older than 3 minutes = unhealthy; Compose restarts it only with an orchestrator that acts on health, so also watch logs).

## 9. PostgreSQL backup and restore

Backups are not automatic. Take them regularly and test restoring.

```bash
mkdir -p backups
# backup (custom format, compressed)
$C exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > backups/hooklens-$(date +%F).dump

# restore into an empty database (stop api and worker first)
$C stop api worker
$C exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner' < backups/hooklens-2026-01-01.dump
$C run --rm migrate
$C up -d
```

Copy dumps off the server (another machine or object storage); a backup on the same disk does not survive losing the disk. Dumps contain captured webhook data and
encrypted secrets: protect them, and remember they are useless without `RELAY_SECRET_KEY`. Run the backup command from cron (for example daily at 03:00) in a small script you keep on the server.

## 10. Database access in production

The database port is not published, so nothing outside the Docker network can reach it. To look inside, run `psql` in the container (over SSH):

```bash
$C exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

Do not add a `ports:` entry to the `db` service. If you really need a desktop GUI such as pgAdmin, publish the port on the server's loopback only
(`127.0.0.1:5433:5432`) temporarily and reach it with `ssh -L 5433:127.0.0.1:5433 user@server`; remove the entry afterwards.

## 11. Logs and monitoring

`LOG_FORMAT=json` writes one JSON object per line with `request_id`, and for the worker `worker_id`, `job_id`, `delivery_id`, `capture_id`, `attempt`, `outcome`.
`docker compose logs -f api worker`. Ship them to your log service if you have one. Logs never contain passwords, tokens, signing secrets or webhook bodies; webhook tokens in the app's access logs are masked (`/hook/***`).
Caddy's log is WARN-level only because its paths would contain tokens. Monitor `GET /ready` with an external uptime checker.

## 12. GitHub Actions and secrets

CI needs none. If you add automatic deployment later (for example SSH to the server), create **Settings → Secrets and variables → Actions → New repository secret**
(e.g. `DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_SSH_KEY`) and use them as `${{ secrets.DEPLOY_SSH_KEY }}`. Put application secrets on the server in `.env.production`, not in GitHub.

## 13. Pre-launch checklist (run it yourself)

- [ ] `docker compose -f docker-compose.prod.yml --env-file .env.production config -q` passes
- [ ] images build; `docker compose ... ps` shows api, worker, frontend healthy
- [ ] `/ready` returns `ready` over HTTPS; the HTTP address redirects to HTTPS
- [ ] `nmap`/`docker ps` shows only 22, 80, 443 reachable; **5432 is not**
- [ ] register → confirm email → create hook → webhook arrives → worker forwards → replay works
- [ ] `docker compose stop worker` during a slow delivery finishes it; killing the worker (`docker kill`) lets another take the job after the lock timeout
- [ ] a backup was taken and restored on a scratch database
- [ ] `/docs` returns 404; response headers include HSTS and `X-Request-ID`
- [ ] `RELAY_SECRET_KEY` and `.env.production` are stored safely and are not in Git
