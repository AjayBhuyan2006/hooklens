from functools import lru_cache
from typing import Literal
from urllib.parse import urlparse

from cryptography.fernet import Fernet
from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


class Settings(BaseSettings):
    """Application settings loaded from environment variables or a .env file.

    There are intentionally no defaults for the database credentials, so the
    app fails fast with a clear error if they are missing.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "HookLens"
    # "production" switches on strict startup checks (see validate_production below)
    # and hides the interactive API docs. "test" is used by the test suite.
    app_env: Literal["development", "test", "production"] = "development"
    # Show /docs, /redoc and /openapi.json? Default: yes, except in production.
    docs_enabled: bool | None = None
    # --- Logging ---
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # "text" is easy to read in a terminal; "json" (one object per line) is for log collectors.
    log_format: Literal["text", "json"] = "text"
    # --- Database connection pool (per process) ---
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_max_overflow: int = Field(default=10, ge=0, le=100)
    # Seconds to wait for a free pooled connection / to open a new one.
    db_pool_timeout: float = Field(default=30.0, gt=0, le=300)
    db_connect_timeout: int = Field(default=10, ge=1, le=120)
    # Recycle connections older than this many seconds (proxies and firewalls drop idle ones).
    db_pool_recycle_seconds: int = Field(default=1800, ge=30, le=86400)
    # The worker touches this file regularly; a container health check looks at its age.
    # Unset = no heartbeat (the default outside Docker).
    worker_heartbeat_file: str | None = None
    # Base URL used to build the public webhook URL returned by the API.
    # The default is only for local development.
    public_base_url: str = "http://localhost:8000"
    # Largest webhook request body (in bytes) that will be captured.
    # Bigger requests are rejected with 413. Default: 1 MiB.
    max_body_bytes: int = Field(default=1_048_576, ge=1)

    # --- Relay (Phase 5) ---
    # Seconds to wait for a destination (connect, send, and each read).
    relay_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    # By default relay destinations on localhost or private networks are
    # refused. Switch this on ONLY for local testing against your own machine.
    relay_allow_private_destinations: bool = False
    # Key used to encrypt sensitive headers (Authorization, ...) so they can
    # be forwarded. Without a key those headers are not forwarded at all.
    # Generate one with:  python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    relay_secret_key: str | None = None

    @field_validator("relay_secret_key")
    @classmethod
    def validate_relay_secret_key(cls, value: str | None) -> str | None:
        """Fail at startup (not on the first webhook) if the key is malformed."""
        if value is None or value.strip() == "":
            return None
        try:
            Fernet(value.strip().encode())
        except ValueError as exc:
            raise ValueError(
                "RELAY_SECRET_KEY is not a valid Fernet key. Generate one with: "
                'python -c "from cryptography.fernet import Fernet; '
                'print(Fernet.generate_key().decode())"'
            ) from exc
        return value.strip()

    # --- Worker and retries (Phase 7) ---
    # How often an idle worker looks for work (seconds).
    worker_poll_interval: float = Field(default=2.0, ge=0.05, le=60)
    # Total tries per delivery (the first one included).
    delivery_max_attempts: int = Field(default=5, ge=1, le=20)
    # Wait before the 2nd try; doubles after every failed try.
    delivery_initial_delay: float = Field(default=5.0, ge=0, le=3600)
    # The wait never grows beyond this (seconds).
    delivery_max_delay: float = Field(default=300.0, ge=0, le=86400)
    # Random +/- share of each wait (0.2 = plus or minus 20 %), so many failed
    # deliveries do not all retry at the same instant.
    delivery_jitter_ratio: float = Field(default=0.2, ge=0, le=1)
    # A job whose worker has been silent this long is assumed dead and is given
    # to another worker (seconds).
    delivery_job_lock_timeout: float = Field(default=120.0, gt=0, le=86400)
    # Extra HTTP status codes (4xx/5xx) that should be retried, comma separated,
    # for example "404,409". 408, 429 and every 5xx are always retried.
    delivery_extra_retry_status_codes: str = ""

    @field_validator("delivery_extra_retry_status_codes")
    @classmethod
    def validate_extra_retry_codes(cls, value: str) -> str:
        for part in (item.strip() for item in value.split(",") if item.strip()):
            if not part.isdigit() or not 400 <= int(part) <= 599:
                raise ValueError(
                    "DELIVERY_EXTRA_RETRY_STATUS_CODES must be comma separated "
                    "HTTP status codes between 400 and 599"
                )
        return value

    @property
    def extra_retry_status_codes(self) -> frozenset[int]:
        return frozenset(
            int(item) for item in self.delivery_extra_retry_status_codes.split(",") if item.strip()
        )

    @model_validator(mode="after")
    def validate_lock_timeout(self) -> "Settings":
        """A running attempt must always finish well before its lease expires,
        otherwise a second worker would start the same job while the first is
        still sending it."""
        if self.delivery_job_lock_timeout < self.relay_timeout_seconds + 10:
            raise ValueError(
                "DELIVERY_JOB_LOCK_TIMEOUT must be at least 10 seconds longer than "
                "RELAY_TIMEOUT_SECONDS"
            )
        return self

    # --- Data retention (Phase 9B) ---
    # Captures older than this many days are deleted by the worker, together with
    # their delivery history. 0 = keep everything (the default: nothing is ever
    # deleted unless you ask for it). A person can choose their own number in the
    # dashboard (up to RETENTION_MAX_DAYS); this is the value for everybody who has not.
    retention_days: int = Field(default=0, ge=0, le=3650)
    retention_max_days: int = Field(default=365, ge=1, le=3650)
    # How often a worker checks whether a cleanup is due (minutes).
    retention_interval_minutes: int = Field(default=60, ge=1, le=10080)
    # Captures deleted per database transaction, and the most batches per pass.
    # Small transactions keep locks short and never stall the delivery queue.
    retention_batch_size: int = Field(default=500, ge=10, le=10000)
    retention_max_batches: int = Field(default=200, ge=1, le=100000)

    @model_validator(mode="after")
    def validate_retention(self) -> "Settings":
        if self.retention_days > self.retention_max_days:
            raise ValueError("RETENTION_DAYS must not be larger than RETENTION_MAX_DAYS")
        return self

    # --- Security (Phase 8) ---
    # Signs the login tokens. Required to run the API (not the worker): a long
    # random value that is NEVER committed. Generate one with:
    #   python -c "import secrets; print(secrets.token_urlsafe(48))"
    auth_secret_key: str | None = None
    # Sessions (sliding expiration). A login lasts SESSION_IDLE_DAYS after the
    # LAST activity; each authenticated request pushes the deadline forward again
    # (at most one database write per SESSION_TOUCH_MINUTES). SESSION_ABSOLUTE_DAYS
    # is a hard cap measured from the login, however active the user is.
    session_idle_days: int = Field(default=10, ge=1, le=60)
    session_absolute_days: int = Field(default=30, ge=1, le=365)
    session_touch_minutes: int = Field(default=5, ge=0, le=1440)
    # Sessions kept per user; signing in on an 11th device ends the oldest one.
    max_sessions_per_user: int = Field(default=10, ge=1, le=100)
    # The login cookie. Secure = only sent over HTTPS: switch it on in production.
    # SameSite "lax" suits a dashboard and API on the same site (localhost, or
    # app.example.com + api.example.com). Use "none" (needs Secure) only when
    # they are on different sites.
    auth_cookie_secure: bool = False
    auth_cookie_samesite: str = Field(default="lax", pattern="^(lax|strict|none)$")
    # Send "Strict-Transport-Security" (only meaningful behind HTTPS).
    enable_hsts: bool = False
    # --- Email (verification links) ---
    # "console" prints the mail (including its link) to the API's terminal: for
    # development only. "smtp" sends it for real. "memory" is for tests.
    email_backend: str = Field(default="console", pattern="^(console|smtp|memory)$")
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_starttls: bool = True
    email_from: str = "HookLens <no-reply@localhost>"
    # Where the dashboard lives; verification links and the Google redirect after
    # sign-in point here.
    frontend_base_url: str = "http://localhost:5173"
    # The 4-digit code emailed at registration: how long it works, how many guesses
    # it allows (there are only 10,000 codes, so keep this low) and the pause
    # before another code may be requested.
    email_code_minutes: int = Field(default=10, ge=1, le=60)
    email_code_max_attempts: int = Field(default=5, ge=1, le=10)
    # "Forgot password" codes have 6 digits (a stolen reset hands over a whole
    # account, so they are harder to guess than the 4-digit sign-up codes).
    password_reset_minutes: int = Field(default=10, ge=1, le=60)
    password_reset_max_attempts: int = Field(default=5, ge=1, le=10)
    # Ask DNS whether the email's domain can receive mail (rejects "a@nonexistent-domain.xyz").
    email_check_deliverability: bool = True

    # --- Google OAuth 2.0 ("Continue with Google") ---
    # Both are created in Google Cloud Console (see the README). Without them the
    # button is hidden and the endpoints answer 404.
    google_client_id: str | None = None
    google_client_secret: str | None = None
    # Must match the "Authorized redirect URI" in Google Cloud Console exactly.
    # Default: PUBLIC_BASE_URL + /api/auth/google/callback
    google_redirect_uri: str | None = None

    # Largest JSON body accepted by the /api endpoints (webhooks use MAX_BODY_BYTES).
    api_max_body_bytes: int = Field(default=65_536, ge=1024)
    # How many reverse proxies sit in front of the API. 0 = use the TCP peer
    # address. With 1, the client address is taken from X-Forwarded-For (the
    # entry the proxy added). Wrong values let clients fake their address and
    # dodge rate limits, so keep 0 unless you really run behind proxies.
    trusted_proxy_hops: int = Field(default=0, ge=0, le=5)

    # Rate limits as "count/seconds" (a fixed window). RATE_LIMIT_ENABLED=false
    # switches all of them off (tests only).
    rate_limit_enabled: bool = True
    rate_limit_login_ip: str = "20/300"
    rate_limit_login_email: str = "5/900"
    rate_limit_register_ip: str = "5/3600"
    rate_limit_resend_email: str = "3/3600"
    rate_limit_resend_ip: str = "10/3600"
    rate_limit_resend_cooldown: str = "1/60"
    rate_limit_verify_ip: str = "30/300"
    rate_limit_verify_email: str = "10/900"
    rate_limit_forgot_ip: str = "10/3600"
    rate_limit_forgot_email: str = "3/3600"
    rate_limit_forgot_cooldown: str = "1/60"
    rate_limit_reset_ip: str = "30/300"
    rate_limit_reset_email: str = "10/900"
    rate_limit_google_ip: str = "30/300"
    rate_limit_webhook: str = "120/60"
    rate_limit_replay: str = "10/60"
    rate_limit_sensitive: str = "30/60"

    @field_validator(
        "rate_limit_login_ip",
        "rate_limit_login_email",
        "rate_limit_register_ip",
        "rate_limit_resend_email",
        "rate_limit_resend_ip",
        "rate_limit_resend_cooldown",
        "rate_limit_verify_ip",
        "rate_limit_verify_email",
        "rate_limit_forgot_ip",
        "rate_limit_forgot_email",
        "rate_limit_forgot_cooldown",
        "rate_limit_reset_ip",
        "rate_limit_reset_email",
        "rate_limit_google_ip",
        "rate_limit_webhook",
        "rate_limit_replay",
        "rate_limit_sensitive",
    )
    @classmethod
    def validate_rate_limit(cls, value: str) -> str:
        parts = value.strip().split("/")
        if len(parts) != 2 or not all(p.isdigit() and int(p) > 0 for p in parts):
            raise ValueError('a rate limit looks like "10/60" (10 requests per 60 seconds)')
        if int(parts[1]) > 86400:
            raise ValueError("a rate limit window can be at most 86400 seconds (one day)")
        return value.strip()

    @field_validator("auth_secret_key")
    @classmethod
    def validate_auth_secret_key(cls, value: str | None) -> str | None:
        if value is None or value.strip() == "":
            return None
        if len(value.strip()) < 32:
            raise ValueError("AUTH_SECRET_KEY must be at least 32 characters long")
        return value.strip()

    @model_validator(mode="after")
    def validate_production(self) -> "Settings":
        """In production, refuse to start with development leftovers.

        Every problem is listed at once, so one restart fixes them all.
        """
        if self.app_env != "production":
            return self
        problems: list[str] = []
        if not self.auth_secret_key:
            problems.append("AUTH_SECRET_KEY must be set (at least 32 random characters)")
        if not self.relay_secret_key:
            problems.append("RELAY_SECRET_KEY must be set (it encrypts signing secrets and forwarded headers)")
        if not self.auth_cookie_secure:
            problems.append("AUTH_COOKIE_SECURE must be true (the login cookie may only travel over HTTPS)")
        if self.relay_allow_private_destinations:
            problems.append("RELAY_ALLOW_PRIVATE_DESTINATIONS must be false (it switches SSRF protection off)")
        if not self.rate_limit_enabled:
            problems.append("RATE_LIMIT_ENABLED must be true")
        if self.email_backend != "smtp":
            problems.append("EMAIL_BACKEND must be smtp (console and memory do not deliver verification emails)")
        elif not self.smtp_host:
            problems.append("SMTP_HOST must be set when EMAIL_BACKEND=smtp")
        for name, value in (("PUBLIC_BASE_URL", self.public_base_url), ("FRONTEND_BASE_URL", self.frontend_base_url)):
            if _is_local_or_plain(value):
                problems.append(f"{name} must be an https:// address that is not localhost (got a development value)")
        origins = self.cors_origin_list
        if not origins:
            problems.append("CORS_ORIGINS must list the dashboard's https origin")
        for origin in origins:
            if _is_local_or_plain(origin):
                problems.append(f"CORS_ORIGINS contains a development or non-https origin: {origin}")
        if len(self.postgres_password) < 12 or self.postgres_password.lower().startswith(("change_me", "changeme", "your_")):
            problems.append("POSTGRES_PASSWORD is too short or still a placeholder (use 12+ random characters)")
        if problems:
            raise ValueError("Unsafe production configuration:\n  - " + "\n  - ".join(problems))
        return self

    @property
    def show_docs(self) -> bool:
        return self.docs_enabled if self.docs_enabled is not None else self.app_env != "production"

    postgres_user: str
    postgres_password: str
    postgres_db: str
    postgres_host: str = "localhost"
    postgres_port: int = 5432

    # Browser origins allowed to call the API (the Vite dev server by default).
    # Comma-separated, for example "http://localhost:5173,http://127.0.0.1:5173".
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    @property
    def cors_origin_list(self) -> list[str]:
        """The allowed origins as a clean list (no spaces, no trailing slash)."""
        origins = (origin.strip().rstrip("/") for origin in self.cors_origins.split(","))
        return [origin for origin in origins if origin]

    @property
    def database_url(self) -> URL:
        """Build the SQLAlchemy URL. URL.create escapes special characters
        in the password, which plain string formatting would not."""
        return URL.create(
            drivername="postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )


def _is_local_or_plain(url: str) -> bool:
    """True for anything that is not an https address of a real host."""
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    return parsed.scheme != "https" or host in {"", "localhost", "127.0.0.1", "::1", "0.0.0.0"} or host.endswith(".localhost")


@lru_cache
def get_settings() -> Settings:
    """Create the settings object once and reuse it."""
    return Settings()
