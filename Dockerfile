# Backend image: used for the API, the worker and the one-off migration job.
# They are the same code started with different commands (see docker-compose*.yml).
#
# Two stages: the first one installs the dependencies into a virtual environment,
# the second one copies only that environment and the code. No pip cache, no
# build tools and no test tools end up in the final image.

# ---- Stage 1: dependencies ----
FROM python:3.11-slim AS builder
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"
COPY requirements.txt .
RUN pip install -r requirements.txt

# ---- Stage 2: runtime ----
FROM python:3.11-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    APP_ENV=production \
    LOG_FORMAT=json

# Do not run as root.
RUN useradd --create-home --uid 10001 hooklens
WORKDIR /srv
COPY --from=builder /opt/venv /opt/venv
COPY alembic.ini .
COPY alembic ./alembic
COPY app ./app
USER hooklens

EXPOSE 8000
# Liveness only (no database): tells Docker the process answers. The load balancer
# or proxy should use /ready, which also checks the database and the migrations.
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health', timeout=3)"]

# --timeout-graceful-shutdown: on SIGTERM uvicorn stops accepting new connections and
# gives running requests this many seconds to finish.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "20"]
