import os
import re
from collections.abc import Generator
from pathlib import Path

from dotenv import dotenv_values

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _configure_test_environment() -> None:
    """Point the app at a dedicated TEST database, before the app is imported.

    Credentials come from the real environment or your .env file, but the
    database name is always forced to "<name>_test". That way the tests can
    never read, write or delete your development data.
    """
    file_values = dotenv_values(PROJECT_ROOT / ".env")

    def pick(key: str, default: str) -> str:
        return os.environ.get(key) or file_values.get(key) or default

    base_db = pick("POSTGRES_DB", "hooklens")
    test_db = base_db if base_db.endswith("_test") else f"{base_db}_test"

    os.environ["POSTGRES_USER"] = pick("POSTGRES_USER", "hooklens_user")
    os.environ["POSTGRES_PASSWORD"] = pick("POSTGRES_PASSWORD", "test_password")
    os.environ["POSTGRES_HOST"] = pick("POSTGRES_HOST", "localhost")
    os.environ["POSTGRES_PORT"] = pick("POSTGRES_PORT", "5432")
    os.environ["POSTGRES_DB"] = test_db
    # A fixed value makes webhook_url assertions deterministic.
    os.environ["PUBLIC_BASE_URL"] = "http://hooks.test.example"
    # Relay behaviour must not depend on the developer's own .env: tests assume
    # private destinations are blocked and no secret key is configured, and
    # opt in per test where they need otherwise.
    os.environ["APP_ENV"] = "test"
    os.environ["LOG_FORMAT"] = "text"
    os.environ["RELAY_ALLOW_PRIVATE_DESTINATIONS"] = "false"
    os.environ["RELAY_SECRET_KEY"] = ""
    os.environ["RELAY_TIMEOUT_SECONDS"] = "10"
    # Same for the worker and retry settings (Phase 7).
    os.environ["WORKER_POLL_INTERVAL"] = "0.05"
    os.environ["DELIVERY_MAX_ATTEMPTS"] = "5"
    os.environ["DELIVERY_INITIAL_DELAY"] = "5"
    os.environ["DELIVERY_MAX_DELAY"] = "300"
    os.environ["DELIVERY_JITTER_RATIO"] = "0.2"
    os.environ["DELIVERY_JOB_LOCK_TIMEOUT"] = "120"
    os.environ["DELIVERY_EXTRA_RETRY_STATUS_CODES"] = ""
    # Same for the security settings (Phase 8). Rate limiting is off by default
    # so that ordinary tests are not throttled; tests that check it switch it on.
    os.environ["AUTH_SECRET_KEY"] = "test-only-secret-key-not-for-real-use-0123456789"
    os.environ["SESSION_IDLE_DAYS"] = "10"
    os.environ["SESSION_ABSOLUTE_DAYS"] = "30"
    os.environ["SESSION_TOUCH_MINUTES"] = "5"
    os.environ["MAX_SESSIONS_PER_USER"] = "10"
    os.environ["EMAIL_BACKEND"] = "memory"
    os.environ["EMAIL_CHECK_DELIVERABILITY"] = "false"
    os.environ["FRONTEND_BASE_URL"] = "http://localhost:5173"
    os.environ["GOOGLE_CLIENT_ID"] = ""
    os.environ["GOOGLE_CLIENT_SECRET"] = ""
    os.environ["AUTH_COOKIE_SECURE"] = "false"
    os.environ["AUTH_COOKIE_SAMESITE"] = "lax"
    os.environ["ENABLE_HSTS"] = "false"
    os.environ["API_MAX_BODY_BYTES"] = "65536"
    os.environ["TRUSTED_PROXY_HOPS"] = "0"
    os.environ["RATE_LIMIT_ENABLED"] = "false"
    for name in (
        "RATE_LIMIT_LOGIN_IP", "RATE_LIMIT_LOGIN_EMAIL", "RATE_LIMIT_REGISTER_IP",
        "RATE_LIMIT_WEBHOOK", "RATE_LIMIT_REPLAY", "RATE_LIMIT_SENSITIVE",
        "RATE_LIMIT_RESEND_EMAIL", "RATE_LIMIT_RESEND_IP", "RATE_LIMIT_VERIFY_IP", "RATE_LIMIT_GOOGLE_IP",
    ):
        os.environ.pop(name, None)


_configure_test_environment()

import pytest  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import Engine, create_engine, text  # noqa: E402
from sqlalchemy.exc import OperationalError  # noqa: E402
from sqlmodel import Session  # noqa: E402

import app.models  # noqa: E402,F401  (registers all tables on SQLModel.metadata)
from alembic import command  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.database.connection import get_engine  # noqa: E402
from app.main import app  # noqa: E402
from tests.relay_support import relay  # noqa: E402,F401  (shared pytest fixture)

# Every table the app owns, children before parents (used by clean_database).
DELETE_ORDER = (
    "delivery_attempts",
    "delivery_jobs",
    "captures",
    "hooks",
    "auth_sessions",
    "email_verification_tokens",
    "password_reset_codes",
    "retention_runs",
    "rate_limit_counters",
    "users",
)

OWNER_EMAIL = "owner@example.com"
OWNER_PASSWORD = "correct horse battery staple"
CSRF_HEADERS = {"X-Requested-By": "hooklens"}


def _assert_is_test_database(engine: Engine) -> None:
    """Safety guard: refuse to touch any database not named *_test."""
    database_name = engine.url.database or ""
    if not database_name.endswith("_test"):
        raise RuntimeError(
            f"Refusing to run tests against database '{database_name}'. "
            "Test databases must end with '_test'."
        )


def _create_test_database_if_missing() -> None:
    settings = get_settings()
    database_name = settings.postgres_db
    if not re.fullmatch(r"[A-Za-z0-9_]+", database_name):
        raise RuntimeError(f"Unsafe test database name: {database_name!r}")

    # CREATE DATABASE cannot run inside a transaction, hence AUTOCOMMIT.
    admin_engine = create_engine(
        settings.database_url.set(database="postgres"),
        isolation_level="AUTOCOMMIT",
    )
    try:
        with admin_engine.connect() as connection:
            exists = connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": database_name},
            ).scalar()
            if not exists:
                connection.execute(text(f'CREATE DATABASE "{database_name}"'))
    finally:
        admin_engine.dispose()


def _rebuild_schema_with_migrations(engine: Engine) -> None:
    """Empty the test database, then build it with the REAL Alembic migrations.

    Using the migrations (not SQLModel.metadata.create_all) means the tests
    fail if a model change is missing its migration.
    """
    _assert_is_test_database(engine)
    with engine.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))

    alembic_config = Config(str(PROJECT_ROOT / "alembic.ini"))
    alembic_config.attributes["configure_logger"] = False
    command.upgrade(alembic_config, "head")


@pytest.fixture
def client() -> TestClient:
    """Client for tests that do not need a database (health, startup)."""
    return TestClient(app)


@pytest.fixture(scope="session")
def database_engine() -> Engine:
    """Build a fresh, migrated schema in the test database once per test run."""
    engine = get_engine()
    _assert_is_test_database(engine)
    try:
        _create_test_database_if_missing()
        _rebuild_schema_with_migrations(engine)
    except OperationalError as exc:
        pytest.fail(
            "Cannot connect to PostgreSQL for the API tests. Start it with "
            "'docker compose up -d' and check the POSTGRES_* values in .env.\n"
            f"Original error: {exc.orig}",
            pytrace=False,
        )
    return engine


def verification_code_for(email: str) -> str:
    """The 4-digit code in the newest verification email sent to `email` (test mailbox)."""
    import re

    from app.services import email_service

    for message in reversed(email_service.OUTBOX):
        if message.to == email.strip().lower():
            found = re.search(r"verification code is: (\d{4})", message.text)
            assert found, message.text
            return found.group(1)
    raise AssertionError(f"no verification email for {email}")


def verify_payload(email: str, code: str | None = None) -> dict:
    """The JSON body for /api/auth/verify-email (the newest emailed code unless one is given)."""
    return {"email": email, "code": code or verification_code_for(email)}


def sign_in(test_client: TestClient, email: str, password: str = OWNER_PASSWORD) -> dict:
    """Register, confirm the email with the emailed code, and sign in (as a
    person would). Returns the user."""
    response = test_client.post("/api/auth/register", json={"email": email, "password": password})
    assert response.status_code == 201, response.text
    verified = test_client.post("/api/auth/verify-email", json=verify_payload(email))
    assert verified.status_code == 200, verified.text
    # Confirming the code already signed this client in. Drop that first session
    # so the explicit login below is the only one (tests that count sessions or
    # logins rely on that).
    with get_engine().begin() as connection:
        connection.execute(
            text("DELETE FROM auth_sessions WHERE user_id IN (SELECT id FROM users WHERE email = :email)"),
            {"email": email.strip().lower()},
        )
    test_client.cookies.clear()
    login = test_client.post("/api/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    return login.json()


@pytest.fixture
def clean_database(database_engine: Engine) -> Engine:
    """The test database with every table emptied."""
    _assert_is_test_database(database_engine)
    with database_engine.begin() as connection:
        # DELETE + setval instead of TRUNCATE ... RESTART IDENTITY: TRUNCATE gives every
        # table and index a new file and syncs each one to disk at commit. With ~10 tables
        # that took several seconds per test on Docker Desktop for Windows; DELETE on
        # small tables is almost free. Children first, so no foreign key is in the way.
        for table in DELETE_ORDER:
            connection.execute(text(f"DELETE FROM {table}"))
        connection.execute(
            text(
                "SELECT setval(format('%I.%I', schemaname, sequencename), 1, false) "
                "FROM pg_sequences WHERE schemaname = 'public'"
            )
        )
    from app.services import email_service

    email_service.OUTBOX.clear()
    return database_engine


@pytest.fixture
def api_client(clean_database: Engine) -> Generator[TestClient, None, None]:
    """A SIGNED-IN client (user owner@example.com) backed by the test database.

    The database is emptied before every test. The client keeps the login
    cookie like a browser and sends the CSRF header on every request, so
    existing tests can use it unchanged. The registered user is `client.user`.
    """
    with TestClient(app, headers=CSRF_HEADERS) as test_client:
        test_client.user = sign_in(test_client, OWNER_EMAIL)
        yield test_client


@pytest.fixture
def other_client(api_client: TestClient) -> Generator[TestClient, None, None]:
    """A second signed-in user (other@example.com) with their own cookie jar."""
    with TestClient(app, headers=CSRF_HEADERS) as second:
        second.user = sign_in(second, "other@example.com")
        yield second


@pytest.fixture
def anonymous_client(clean_database: Engine) -> Generator[TestClient, None, None]:
    """A client that is not signed in (CSRF header set, no cookie)."""
    with TestClient(app, headers=CSRF_HEADERS) as test_client:
        yield test_client


@pytest.fixture
def override_settings():
    """Change settings for one test: override_settings(rate_limit_enabled=True)."""
    from app.core.config import Settings

    previous = app.dependency_overrides.get(get_settings)

    def apply(**changes) -> Settings:
        base = (previous or get_settings)()
        updated = base.model_copy(update=changes)
        app.dependency_overrides[get_settings] = lambda: updated
        return updated

    yield apply
    if previous is None:
        app.dependency_overrides.pop(get_settings, None)
    else:
        app.dependency_overrides[get_settings] = previous


@pytest.fixture
def db_session(database_engine: Engine) -> Generator[Session, None, None]:
    """A session for arranging or checking data directly in the test database."""
    with Session(database_engine) as session:
        yield session
