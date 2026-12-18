"""Phase 10: production configuration checks, readiness, request ids, structured logging, worker guards."""

import json
import logging
import threading
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlmodel import Session

from app.core import readiness
from app.core.config import Settings
from app.core.logging_config import JsonFormatter, TextFormatter, configure_logging
from app.core.request_context import new_request_id
from app.main import create_app
from app.worker import Worker

GOOD_PRODUCTION: dict[str, Any] = {
    "app_env": "production",
    "postgres_user": "hooklens",
    "postgres_password": "a-long-random-password-1234",
    "postgres_db": "hooklens",
    "auth_secret_key": "x" * 48,
    "relay_secret_key": "ZmVybmV0LWtleS1mb3ItdGVzdHMtb25seS0xMjM0NTY3ODk=",  # replaced below with a real Fernet key
    "auth_cookie_secure": True,
    "email_backend": "smtp",
    "smtp_host": "smtp.example.com",
    "public_base_url": "https://hooks.example.com",
    "frontend_base_url": "https://hooks.example.com",
    "cors_origins": "https://hooks.example.com",
}


def production(**changes: Any) -> Settings:
    from cryptography.fernet import Fernet

    values = {**GOOD_PRODUCTION, "rate_limit_enabled": True, "relay_allow_private_destinations": False, "relay_secret_key": Fernet.generate_key().decode(), **changes}
    return Settings(_env_file=None, **values)


# ---------------------------------------------------------------- configuration


def test_a_complete_production_configuration_is_accepted() -> None:
    settings = production()
    assert settings.app_env == "production"
    assert settings.show_docs is False  # docs are off in production by default


@pytest.mark.parametrize(
    "changes,fragment",
    [
        ({"auth_secret_key": None}, "AUTH_SECRET_KEY"),
        ({"relay_secret_key": None}, "RELAY_SECRET_KEY"),
        ({"auth_cookie_secure": False}, "AUTH_COOKIE_SECURE"),
        ({"relay_allow_private_destinations": True}, "RELAY_ALLOW_PRIVATE_DESTINATIONS"),
        ({"rate_limit_enabled": False}, "RATE_LIMIT_ENABLED"),
        ({"email_backend": "console"}, "EMAIL_BACKEND"),
        ({"email_backend": "memory"}, "EMAIL_BACKEND"),
        ({"smtp_host": None}, "SMTP_HOST"),
        ({"public_base_url": "http://hooks.example.com"}, "PUBLIC_BASE_URL"),
        ({"public_base_url": "https://localhost:8000"}, "PUBLIC_BASE_URL"),
        ({"frontend_base_url": "http://localhost:5173"}, "FRONTEND_BASE_URL"),
        ({"cors_origins": "http://localhost:5173"}, "CORS_ORIGINS"),
        ({"cors_origins": "https://ok.example.com,http://127.0.0.1:5173"}, "CORS_ORIGINS"),
        ({"cors_origins": ""}, "CORS_ORIGINS"),
        ({"postgres_password": "short"}, "POSTGRES_PASSWORD"),
        ({"postgres_password": "change_me_please_now"}, "POSTGRES_PASSWORD"),
    ],
)
def test_each_unsafe_production_value_is_refused_by_name(changes: dict[str, Any], fragment: str) -> None:
    with pytest.raises(ValueError, match=fragment):
        production(**changes)


def test_all_problems_are_reported_together() -> None:
    with pytest.raises(ValueError) as caught:
        production(auth_cookie_secure=False, rate_limit_enabled=False, public_base_url="http://localhost")
    message = str(caught.value)
    assert message.count("\n  - ") >= 3


def test_the_error_never_contains_the_secret_values() -> None:
    with pytest.raises(ValueError) as caught:
        production(postgres_password="short", auth_cookie_secure=False)
    assert "short" not in str(caught.value).replace("too short", "")


def test_development_and_test_environments_are_not_restricted() -> None:
    dev = Settings(_env_file=None, app_env="development", postgres_user="u", postgres_password="x", postgres_db="d", auth_cookie_secure=False, rate_limit_enabled=False)
    assert dev.show_docs is True  # no production rules applied: insecure values are accepted


def test_docs_can_be_switched_on_explicitly_in_production() -> None:
    assert production(docs_enabled=True).show_docs is True


def test_invalid_environment_names_and_log_settings_are_refused() -> None:
    base = {"postgres_user": "u", "postgres_password": "x", "postgres_db": "d", "_env_file": None}
    for bad in ({"app_env": "staging"}, {"log_format": "xml"}, {"log_level": "CHATTY"}, {"db_pool_size": 0}):
        with pytest.raises(ValueError):
            Settings(**base, **bad)


# -------------------------------------------------------------------- the app


def test_docs_are_hidden_in_production_and_visible_in_development(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.main.get_settings", lambda: production())
    hidden = TestClient(create_app())
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert hidden.get(path).status_code == 404
    monkeypatch.undo()
    shown = TestClient(create_app())
    assert shown.get("/docs").status_code == 200
    assert shown.get("/openapi.json").status_code == 200


def test_debug_mode_is_never_on() -> None:
    assert create_app().debug is False


def test_an_unexpected_error_returns_a_generic_500_without_details(monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app()

    @app.get("/boom")
    def boom() -> None:
        raise RuntimeError("secret internal detail postgres://user:pw@host")

    response = TestClient(app, raise_server_exceptions=False).get("/boom")
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
    assert "secret" not in response.text and "pw@host" not in response.text


# --------------------------------------------------------- health and readiness


def test_health_does_not_touch_the_database(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def explode(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("/health must not use the database")

    monkeypatch.setattr("app.routers.health.get_engine", explode)
    assert client.get("/health").status_code == 200


def test_ready_is_ok_when_the_database_is_migrated(client: TestClient) -> None:
    response = client.get("/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "database": "ok", "schema": "ok"}


def test_ready_reports_an_outdated_schema_with_503(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(readiness, "expected_revision", lambda: "ffffffffffff")
    response = client.get("/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "not_ready", "database": "ok", "schema": "outdated"}


def test_ready_reports_an_unreachable_database_without_details(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    dead = create_engine("postgresql+psycopg://nobody:secretpw@127.0.0.1:1/none", connect_args={"connect_timeout": 1})
    monkeypatch.setattr("app.routers.health.get_engine", lambda: dead)
    response = client.get("/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "not_ready", "database": "error", "schema": "unknown"}
    assert "secretpw" not in response.text and "127.0.0.1" not in response.text


def test_ready_without_a_migration_table_is_not_ready(client: TestClient, database_engine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(readiness, "expected_revision", lambda: "does-not-matter")
    from sqlalchemy import text

    with database_engine.begin() as connection:
        connection.execute(text("ALTER TABLE alembic_version RENAME TO alembic_version_x"))
    try:
        assert client.get("/ready").status_code == 503
    finally:
        with database_engine.begin() as connection:
            connection.execute(text("ALTER TABLE alembic_version_x RENAME TO alembic_version"))


# ------------------------------------------------------------------ request ids


def test_every_response_carries_a_request_id(client: TestClient) -> None:
    first = client.get("/health").headers["x-request-id"]
    second = client.get("/health").headers["x-request-id"]
    assert first != second and len(first) == 32


def test_a_harmless_incoming_request_id_is_kept(client: TestClient) -> None:
    assert client.get("/health", headers={"X-Request-ID": "trace-abc_123.4"}).headers["x-request-id"] == "trace-abc_123.4"


@pytest.mark.parametrize("bad", ["short", "x" * 65, "has space in it!", 'quote"inside-123', "semi;colon-12345"])
def test_an_unsafe_incoming_request_id_is_replaced(client: TestClient, bad: str) -> None:
    value = client.get("/health", headers={"X-Request-ID": bad}).headers["x-request-id"]
    assert value != bad and len(value) == 32


def test_request_id_is_also_on_errors(client: TestClient) -> None:
    assert client.get("/api/hooks").headers["x-request-id"]  # 401 (not signed in)
    assert client.get("/no/such/path").headers["x-request-id"]  # 404


def test_new_request_id_rules() -> None:
    assert new_request_id(None) != new_request_id(None)
    assert new_request_id("abcdefgh") == "abcdefgh"


# ----------------------------------------------------------------------- logging


def record(message: str = "hello", **extra: Any) -> logging.LogRecord:
    rec = logging.LogRecord("hooklens.test", logging.INFO, __file__, 10, message, None, None)
    for key, value in extra.items():
        setattr(rec, key, value)
    return rec


def test_json_lines_are_valid_json_with_identifiers() -> None:
    line = JsonFormatter().format(record("Job 5 try 1 of 5: delivered", job_id=5, capture_id=9, delivery_id="d-1", request_id="r1"))
    data = json.loads(line)
    assert data["message"] == "Job 5 try 1 of 5: delivered"
    assert data["job_id"] == 5 and data["capture_id"] == 9 and data["delivery_id"] == "d-1" and data["request_id"] == "r1"
    assert data["level"] == "INFO" and data["logger"] == "hooklens.test" and "ts" in data


def test_only_allowed_fields_reach_the_json_line() -> None:
    data = json.loads(JsonFormatter().format(record(password="hunter2", authorization="Bearer abc", body="secret body", job_id=1)))
    assert data["job_id"] == 1
    for forbidden in ("password", "authorization", "body"):
        assert forbidden not in data
    assert "hunter2" not in json.dumps(data) and "Bearer abc" not in json.dumps(data)


def test_exceptions_are_logged_as_class_and_place_only() -> None:
    try:
        raise ValueError("postgres://user:topsecret@db/x")
    except ValueError:
        import sys

        rec = logging.LogRecord("t", logging.ERROR, __file__, 1, "failed", None, sys.exc_info())
    json_line = JsonFormatter().format(rec)
    text_line = TextFormatter().format(rec)
    for line in (json_line, text_line):
        assert "topsecret" not in line and "Traceback" not in line
        assert "ValueError" in line
    assert json.loads(json_line)["exc_where"].startswith("test_production_readiness.py:")


def test_configured_logging_masks_webhook_tokens_and_adds_request_ids(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", "json")
    try:
        logging.getLogger("uvicorn.access").info('127.0.0.1 - "POST /hook/SECRETTOKEN123 HTTP/1.1" 200')
        out = capsys.readouterr().out
        assert "SECRETTOKEN123" not in out and "/hook/***" in out
    finally:
        configure_logging("INFO", "text")


def test_json_logging_through_the_app_carries_the_request_id(capsys: pytest.CaptureFixture[str]) -> None:
    app = create_app()
    configure_logging("INFO", "json")

    @app.get("/log-me")
    def log_me() -> dict[str, str]:
        logging.getLogger("hooklens.test").info("inside a request")
        return {"ok": "1"}

    try:
        response = TestClient(app).get("/log-me", headers={"X-Request-ID": "req-12345678"})
        lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
        mine = next(line for line in lines if line["message"] == "inside a request")
        assert mine["request_id"] == "req-12345678" == response.headers["x-request-id"]
    finally:
        configure_logging("INFO", "text")


def test_the_worker_logs_delivery_identifiers_but_no_destination_or_body(api_client: TestClient, relay, caplog: pytest.LogCaptureFixture) -> None:
    from tests.relay_support import make_hook, send

    caplog.set_level(logging.INFO)
    hook = make_hook(api_client)
    send(api_client, hook, content=b"super-secret-body", headers={"Authorization": "Bearer topsecret"})
    delivered = [r for r in caplog.records if r.name == "app.services.job_processor"]
    assert delivered and getattr(delivered[-1], "delivery_id", None) and delivered[-1].job_id
    everything = "\n".join(JsonFormatter().format(r) for r in caplog.records)
    for secret in ("super-secret-body", "topsecret", "relay.example.com"):
        assert secret not in everything


# ------------------------------------------------------------------------ worker


def test_the_worker_touches_its_heartbeat_file(tmp_path, database_engine) -> None:
    beat = tmp_path / "beat"
    settings = Settings(_env_file=None, postgres_user="u", postgres_password="p", postgres_db="d", worker_heartbeat_file=str(beat))
    worker = Worker(settings=settings, session_factory=lambda: Session(database_engine), secret_box=None)
    assert not beat.exists()
    worker.beat()
    assert beat.exists()


def test_a_heartbeat_problem_does_not_stop_the_worker(tmp_path, database_engine) -> None:
    settings = Settings(_env_file=None, postgres_user="u", postgres_password="p", postgres_db="d", worker_heartbeat_file=str(tmp_path / "no" / "such" / "dir" / "f"))
    Worker(settings=settings, session_factory=lambda: Session(database_engine), secret_box=None).beat()  # no exception


def test_an_unexpected_error_in_the_loop_does_not_kill_the_worker(database_engine, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.worker as worker_module

    monkeypatch.setattr(worker_module, "ERROR_PAUSE_SECONDS", 0.01)
    settings = Settings(_env_file=None, postgres_user="u", postgres_password="p", postgres_db="d", worker_poll_interval=0.05)
    stop = threading.Event()
    worker = Worker(settings=settings, session_factory=lambda: Session(database_engine), secret_box=None, stop_event=stop)
    calls = {"n": 0}

    def flaky() -> bool:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("bug with a secret detail")
        if calls["n"] >= 3:
            stop.set()
        return False

    monkeypatch.setattr(worker, "run_once", flaky)
    monkeypatch.setattr(worker, "run_retention", lambda: None)
    worker.run()  # returns normally after the second round, instead of raising
    assert calls["n"] >= 3


def test_a_stop_request_ends_the_loop_promptly(database_engine, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(_env_file=None, postgres_user="u", postgres_password="p", postgres_db="d", worker_poll_interval=30)
    stop = threading.Event()
    worker = Worker(settings=settings, session_factory=lambda: Session(database_engine), secret_box=None, stop_event=stop)
    monkeypatch.setattr(worker, "run_once", lambda: False)
    monkeypatch.setattr(worker, "run_retention", lambda: None)
    thread = threading.Thread(target=worker.run)
    thread.start()
    stop.set()  # the poll interval is 30 s, but the wait is interrupted
    thread.join(timeout=5)
    assert not thread.is_alive()


# -------------------------------------------------------------------- database


def test_the_connection_pool_follows_the_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.database import connection

    settings = Settings(_env_file=None, postgres_user="u", postgres_password="p", postgres_db="d", db_pool_size=3, db_max_overflow=1, db_pool_timeout=7, db_connect_timeout=4)
    monkeypatch.setattr(connection, "get_settings", lambda: settings)
    connection.get_engine.cache_clear()
    try:
        engine = connection.get_engine()
        assert engine.pool.size() == 3 and engine.pool._max_overflow == 1 and engine.pool.timeout() == 7  # noqa: SLF001
    finally:
        connection.get_engine.cache_clear()
