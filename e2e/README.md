# End-to-end test

`full-flow.mjs` drives a real Chromium through the whole product (see the header of the file).

It is NOT part of `pytest` or `npm test`: it needs the full stack running. Use a development
database only: the script registers one throw-away user (`e2e-<time>@example.com`).

## Prepare the stack (PowerShell, three more windows besides the database)

```powershell
# .env must contain: EMAIL_BACKEND=console  EMAIL_CHECK_DELIVERABILITY=false
#                    RELAY_ALLOW_PRIVATE_DESTINATIONS=true   DELIVERY_MAX_ATTEMPTS=1
# (the test destination is on 127.0.0.1, which the SSRF protection blocks otherwise)
.\.venv\Scripts\Activate.ps1
docker compose up -d db
alembic upgrade head
uvicorn app.main:app --port 8000 *> api.log          # window 1
python -m app.worker                                  # window 2
cd frontend; npm run dev                              # window 3
```

## Run

```powershell
cd e2e
npm install
npx playwright install chromium
$env:E2E_API_LOG = "..\api.log"
npm test
```

Optional: `E2E_DASHBOARD_URL`, `E2E_API_URL`, `E2E_RECEIVER_PORT`.
Registration is rate limited (5 per hour per address); if you rerun many times, wait or
clear it with `TRUNCATE rate_limit_counters;` in the development database.
