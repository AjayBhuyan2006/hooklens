import json
import logging
from collections.abc import Iterator
from datetime import timedelta
from typing import Any
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, select

from app.core.config import get_settings
from app.core.time import utc_now
from app.main import app
from app.models import Capture
from app.repositories import capture_repository

HOOKS_URL = "/api/hooks"
SMALL_LIMIT = 100


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def make_hook(client: TestClient, **body: Any) -> dict[str, Any]:
    response = client.post(HOOKS_URL, json=body)
    assert response.status_code == 201, response.text
    return response.json()


def hook_path(hook: dict[str, Any]) -> str:
    return f"/hook/{hook['token']}"


def app_log_text(caplog: pytest.LogCaptureFixture) -> str:
    """Log text written by this application (not by the test client library,
    which logs request URLs itself)."""
    return "\n".join(
        record.getMessage() for record in caplog.records if record.name.startswith("app")
    )


def stored_captures(db_session: Session) -> list[Capture]:
    """Read captures straight from the database, bypassing any cached objects."""
    db_session.expire_all()
    return list(db_session.exec(select(Capture).order_by(Capture.id)).all())


def only_capture(db_session: Session) -> Capture:
    captures = stored_captures(db_session)
    assert len(captures) == 1
    return captures[0]


@pytest.fixture
def hook(api_client: TestClient) -> dict[str, Any]:
    return make_hook(api_client, name="catcher test")


@pytest.fixture
def small_body_limit() -> Iterator[int]:
    """Lower MAX_BODY_BYTES to SMALL_LIMIT for one test."""
    settings = get_settings().model_copy(update={"max_body_bytes": SMALL_LIMIT})
    app.dependency_overrides[get_settings] = lambda: settings
    yield SMALL_LIMIT
    app.dependency_overrides.pop(get_settings, None)


# --------------------------------------------------------------------------
# HTTP methods
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "method", ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"]
)
def test_every_supported_method_is_captured(
    api_client: TestClient, db_session: Session, hook: dict[str, Any], method: str
) -> None:
    response = api_client.request(method, hook_path(hook))

    assert response.status_code == 200
    if method != "HEAD":  # HEAD responses never have a body
        assert response.json()["message"] == "Webhook captured successfully"
    assert only_capture(db_session).method == method


def test_unsupported_method_is_rejected_and_not_captured(
    api_client: TestClient, db_session: Session, hook: dict[str, Any]
) -> None:
    response = api_client.request("TRACE", hook_path(hook))

    assert response.status_code == 405
    assert stored_captures(db_session) == []


# --------------------------------------------------------------------------
# Response and persistence
# --------------------------------------------------------------------------


def test_response_contains_message_and_the_stored_capture_id(
    api_client: TestClient, db_session: Session, hook: dict[str, Any]
) -> None:
    response = api_client.post(hook_path(hook), json={"event": "ping"})

    assert response.status_code == 200
    body = response.json()
    assert body == {"message": "Webhook captured successfully", "capture_id": body["capture_id"]}
    assert only_capture(db_session).id == body["capture_id"]


def test_capture_is_saved_before_the_response_and_ids_are_unique(
    api_client: TestClient, db_session: Session, hook: dict[str, Any]
) -> None:
    ids = [api_client.post(hook_path(hook), content=b"x").json()["capture_id"] for _ in range(3)]

    assert len(set(ids)) == 3
    assert [capture.id for capture in stored_captures(db_session)] == ids


def test_capture_metadata(
    api_client: TestClient, db_session: Session, hook: dict[str, Any]
) -> None:
    before = utc_now()

    api_client.post(hook_path(hook), content=b"hello")

    capture = only_capture(db_session)
    assert capture.hook_id == hook["id"]
    assert capture.method == "POST"
    assert capture.path == hook_path(hook)
    assert capture.ip_address == "testclient"
    assert capture.received_at.tzinfo is not None
    assert before - timedelta(seconds=1) <= capture.received_at <= utc_now() + timedelta(seconds=1)


def test_captures_are_stored_against_the_right_hook(
    api_client: TestClient, db_session: Session
) -> None:
    first = make_hook(api_client, name="first")
    second = make_hook(api_client, name="second")

    api_client.post(hook_path(first), content=b"for-first")
    api_client.post(hook_path(second), content=b"for-second")

    by_body = {capture.body: capture.hook_id for capture in stored_captures(db_session)}
    assert by_body == {b"for-first": first["id"], b"for-second": second["id"]}


def test_webhook_url_returned_by_the_hook_api_works(
    api_client: TestClient, db_session: Session
) -> None:
    created = make_hook(api_client)
    path = urlparse(created["webhook_url"]).path

    assert path == hook_path(created)
    assert api_client.post(path, content=b"via webhook_url").status_code == 200
    assert only_capture(db_session).body == b"via webhook_url"


def test_trailing_slash_still_reaches_the_hook(
    api_client: TestClient, db_session: Session, hook: dict[str, Any]
) -> None:
    response = api_client.post(hook_path(hook) + "/", content=b"slash")

    assert response.status_code == 200
    capture = only_capture(db_session)
    assert capture.method == "POST"
    assert capture.body == b"slash"


def test_capture_does_not_depend_on_the_relay_url(
    api_client: TestClient, db_session: Session
) -> None:
    # Phase 5 queues a relay for this hook, but the test suite replaces the
    # delivery runner (see conftest), so nothing is contacted here.
    relay_hook = make_hook(api_client, relay_url="https://relay.example.com/never-called")

    response = api_client.post(hook_path(relay_hook), json={"a": 1})

    assert response.status_code == 200
    assert only_capture(db_session).hook_id == relay_hook["id"]


# --------------------------------------------------------------------------
# Body types
# --------------------------------------------------------------------------


def test_json_body_is_stored_exactly(
    api_client: TestClient, db_session: Session, hook: dict[str, Any]
) -> None:
    raw = b'{"event":  "payment.succeeded",\n  "amount": 1999}'  # odd spacing kept

    api_client.post(hook_path(hook), content=raw, headers={"Content-Type": "application/json"})

    capture = only_capture(db_session)
    assert capture.body == raw
    assert capture.body_size == len(raw)
    assert capture.headers["content-type"] == "application/json"


def test_invalid_json_is_captured_not_rejected(
    api_client: TestClient, db_session: Session, hook: dict[str, Any]
) -> None:
    raw = b"{this is not json"

    response = api_client.post(
        hook_path(hook), content=raw, headers={"Content-Type": "application/json"}
    )

    assert response.status_code == 200
    assert only_capture(db_session).body == raw


def test_plain_text_body(
    api_client: TestClient, db_session: Session, hook: dict[str, Any]
) -> None:
    raw = "héllo wörld ✓".encode()

    api_client.post(hook_path(hook), content=raw, headers={"Content-Type": "text/plain"})

    capture = only_capture(db_session)
    assert capture.body == raw
    assert capture.body.decode() == "héllo wörld ✓"
    assert capture.body_size == len(raw)  # bytes, not characters


def test_urlencoded_form_body(
    api_client: TestClient, db_session: Session, hook: dict[str, Any]
) -> None:
    api_client.post(hook_path(hook), data={"name": "Ada", "note": "a b&c"})

    capture = only_capture(db_session)
    assert capture.body == b"name=Ada&note=a+b%26c"
    assert capture.headers["content-type"] == "application/x-www-form-urlencoded"


def test_multipart_form_body_is_stored_raw(
    api_client: TestClient, db_session: Session, hook: dict[str, Any]
) -> None:
    file_bytes = bytes(range(256))

    api_client.post(
        hook_path(hook),
        data={"field": "value"},
        files={"upload": ("data.bin", file_bytes, "application/octet-stream")},
    )

    capture = only_capture(db_session)
    assert capture.headers["content-type"].startswith("multipart/form-data; boundary=")
    assert b'name="field"' in capture.body
    assert file_bytes in capture.body  # the file bytes survive untouched
    assert capture.body_size == len(capture.body)


@pytest.mark.parametrize(
    "raw",
    [
        bytes(range(256)),  # every possible byte value, including NUL
        b"\xff\xfe\x00\x80\x81",  # not valid UTF-8
        b"\x00" * 64,
        bytes(range(256)) * 400,  # ~100 KB
    ],
    ids=["all-byte-values", "invalid-utf8", "nul-bytes", "100kb"],
)
def test_binary_body_round_trips_byte_for_byte(
    api_client: TestClient, db_session: Session, hook: dict[str, Any], raw: bytes
) -> None:
    response = api_client.post(
        hook_path(hook), content=raw, headers={"Content-Type": "application/octet-stream"}
    )

    assert response.status_code == 200
    capture = only_capture(db_session)
    assert capture.body == raw
    assert capture.body_size == len(raw)


@pytest.mark.parametrize("method", ["POST", "GET", "PUT", "DELETE"])
def test_empty_body(
    api_client: TestClient, db_session: Session, hook: dict[str, Any], method: str
) -> None:
    response = api_client.request(method, hook_path(hook))

    assert response.status_code == 200
    capture = only_capture(db_session)
    assert capture.body == b""
    assert capture.body_size == 0


def test_body_is_stored_as_bytea_not_text(
    api_client: TestClient, db_session: Session, hook: dict[str, Any]
) -> None:
    api_client.post(hook_path(hook), content=b"\x00\x01abc")

    row = db_session.execute(
        text("SELECT pg_typeof(body)::text, octet_length(body) FROM captures")
    ).one()
    assert tuple(row) == ("bytea", 5)


# --------------------------------------------------------------------------
# Query parameters
# --------------------------------------------------------------------------


def test_query_parameters_are_captured(
    api_client: TestClient, db_session: Session, hook: dict[str, Any]
) -> None:
    api_client.get(hook_path(hook) + "?source=stripe&msg=two%20words&flag=")

    assert only_capture(db_session).query_params == {
        "source": ["stripe"],
        "msg": ["two words"],
        "flag": [""],
    }


def test_repeated_query_parameters_are_all_kept(
    api_client: TestClient, db_session: Session, hook: dict[str, Any]
) -> None:
    api_client.get(hook_path(hook) + "?tag=a&tag=b&other=1&tag=c")

    assert only_capture(db_session).query_params == {"tag": ["a", "b", "c"], "other": ["1"]}


def test_no_query_string_stores_an_empty_object(
    api_client: TestClient, db_session: Session, hook: dict[str, Any]
) -> None:
    api_client.get(hook_path(hook))

    assert only_capture(db_session).query_params == {}


def test_nul_byte_in_query_string_does_not_break_capture(
    api_client: TestClient, db_session: Session, hook: dict[str, Any]
) -> None:
    response = api_client.get(hook_path(hook) + "?a=%00x&b%00=1")

    assert response.status_code == 200
    assert only_capture(db_session).query_params == {"a": ["\\x00x"], "b\\x00": ["1"]}


# --------------------------------------------------------------------------
# Headers and redaction
# --------------------------------------------------------------------------


def test_headers_are_captured_lowercased(
    api_client: TestClient, db_session: Session, hook: dict[str, Any]
) -> None:
    api_client.post(
        hook_path(hook),
        content=b"x",
        headers={"X-GitHub-Event": "push", "Stripe-Signature": "t=1,v1=abc"},
    )

    headers = only_capture(db_session).headers
    assert headers["x-github-event"] == "push"
    assert headers["stripe-signature"] == "t=1,v1=abc"
    assert "user-agent" in headers
    assert "host" in headers


def test_repeated_headers_are_joined(
    api_client: TestClient, db_session: Session, hook: dict[str, Any]
) -> None:
    api_client.post(
        hook_path(hook), headers=[("X-Multi", "one"), ("X-Multi", "two"), ("X-Single", "s")]
    )

    headers = only_capture(db_session).headers
    assert headers["x-multi"] == "one, two"
    assert headers["x-single"] == "s"


SECRETS = {
    "Authorization": "Bearer top-secret-bearer-value",
    "Cookie": "session=top-secret-cookie-value",
    "Proxy-Authorization": "Basic top-secret-proxy-value",
    "X-Api-Key": "top-secret-api-key-value",
    "X-Auth-Token": "top-secret-auth-token-value",
    "X-My-App-Secret": "top-secret-custom-value",
}


def test_sensitive_headers_are_redacted(
    api_client: TestClient, db_session: Session, hook: dict[str, Any]
) -> None:
    api_client.post(
        hook_path(hook), content=b"x", headers={**SECRETS, "X-Harmless": "visible"}
    )

    headers = only_capture(db_session).headers
    for name in SECRETS:
        assert headers[name.lower()] == "[REDACTED]", name
    assert headers["x-harmless"] == "visible"


def test_secret_values_are_not_stored_anywhere(
    api_client: TestClient, db_session: Session, hook: dict[str, Any]
) -> None:
    api_client.post(hook_path(hook), content=b"x", headers=SECRETS)

    # Look at the raw database row, not only at the parsed Python object.
    raw_row = db_session.execute(text("SELECT row_to_json(captures)::text FROM captures")).scalar()
    assert raw_row is not None
    for value in SECRETS.values():
        assert value not in raw_row
        assert value.split()[-1] not in raw_row


def test_secret_values_are_not_logged_or_returned(
    api_client: TestClient, hook: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    response = api_client.post(hook_path(hook), content=b"x", headers=SECRETS)

    for value in SECRETS.values():
        assert value not in response.text
        assert value not in caplog.text
    assert hook["token"] not in app_log_text(caplog)


# --------------------------------------------------------------------------
# Hook state: unknown, inactive, deleted
# --------------------------------------------------------------------------


def test_unknown_token_returns_404_and_stores_nothing(
    api_client: TestClient, db_session: Session
) -> None:
    response = api_client.post("/hook/this-token-does-not-exist", content=b"x")

    assert response.status_code == 404
    assert response.json() == {"detail": "Hook not found"}
    assert stored_captures(db_session) == []


def test_inactive_hook_is_rejected_and_stores_nothing(
    api_client: TestClient, db_session: Session, hook: dict[str, Any]
) -> None:
    api_client.patch(f"{HOOKS_URL}/{hook['id']}", json={"is_active": False})

    response = api_client.post(hook_path(hook), content=b"x")

    assert response.status_code == 403
    assert response.json() == {"detail": "Hook is inactive"}
    assert stored_captures(db_session) == []


def test_reactivated_hook_accepts_requests_again(
    api_client: TestClient, db_session: Session, hook: dict[str, Any]
) -> None:
    hook_url = f"{HOOKS_URL}/{hook['id']}"
    api_client.patch(hook_url, json={"is_active": False})
    assert api_client.post(hook_path(hook), content=b"x").status_code == 403

    api_client.patch(hook_url, json={"is_active": True})

    assert api_client.post(hook_path(hook), content=b"y").status_code == 200
    assert only_capture(db_session).body == b"y"


def test_deleted_hook_returns_404_and_its_captures_are_gone(
    api_client: TestClient, db_session: Session, hook: dict[str, Any]
) -> None:
    assert api_client.post(hook_path(hook), content=b"x").status_code == 200
    assert api_client.delete(f"{HOOKS_URL}/{hook['id']}").status_code == 204

    response = api_client.post(hook_path(hook), content=b"again")

    assert response.status_code == 404
    assert stored_captures(db_session) == []


# --------------------------------------------------------------------------
# Body size limit
# --------------------------------------------------------------------------


def test_default_limit_is_one_mebibyte() -> None:
    assert get_settings().max_body_bytes == 1_048_576


def test_body_exactly_at_the_limit_is_accepted(
    api_client: TestClient,
    db_session: Session,
    hook: dict[str, Any],
    small_body_limit: int,
) -> None:
    raw = b"a" * small_body_limit

    assert api_client.post(hook_path(hook), content=raw).status_code == 200
    assert only_capture(db_session).body == raw


def test_body_over_the_limit_is_rejected_with_413(
    api_client: TestClient,
    db_session: Session,
    hook: dict[str, Any],
    small_body_limit: int,
) -> None:
    response = api_client.post(hook_path(hook), content=b"a" * (small_body_limit + 1))

    assert response.status_code == 413
    assert str(small_body_limit) in response.json()["detail"]
    assert stored_captures(db_session) == []


def test_oversized_body_without_content_length_is_rejected_while_streaming(
    api_client: TestClient,
    db_session: Session,
    hook: dict[str, Any],
    small_body_limit: int,
) -> None:
    def chunks() -> Iterator[bytes]:
        yield b"a" * 60
        yield b"b" * 60  # 120 bytes in total, sent without a Content-Length

    response = api_client.post(hook_path(hook), content=chunks())

    assert response.status_code == 413
    assert stored_captures(db_session) == []


def test_streamed_body_within_the_limit_is_accepted(
    api_client: TestClient,
    db_session: Session,
    hook: dict[str, Any],
    small_body_limit: int,
) -> None:
    def chunks() -> Iterator[bytes]:
        yield b"a" * 40
        yield b"b" * 40

    assert api_client.post(hook_path(hook), content=chunks()).status_code == 200
    assert only_capture(db_session).body == b"a" * 40 + b"b" * 40


def test_oversized_request_to_unknown_token_is_404_not_413(
    api_client: TestClient, small_body_limit: int
) -> None:
    response = api_client.post("/hook/nope", content=b"a" * (small_body_limit + 1))

    assert response.status_code == 404


@pytest.mark.parametrize("value", ["abc", "-5", "1_0", " 12", "1.5", ""])
def test_invalid_content_length_header_is_rejected(
    api_client: TestClient, db_session: Session, hook: dict[str, Any], value: str
) -> None:
    response = api_client.post(hook_path(hook), headers={"Content-Length": value})

    assert response.status_code == 400
    assert stored_captures(db_session) == []


# --------------------------------------------------------------------------
# Storage failure
# --------------------------------------------------------------------------


def test_database_failure_returns_503_without_leaking_data(
    api_client: TestClient,
    hook: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def failing_save(session: Session, capture: Capture, job_factory=None) -> int:
        raise OperationalError("INSERT ...", {"body": "secret-body-xyz"}, Exception("db down"))

    monkeypatch.setattr(capture_repository, "save", failing_save)
    caplog.set_level(logging.DEBUG)

    response = api_client.post(hook_path(hook), content=b"secret-body-xyz")

    assert response.status_code == 503
    assert response.json() == {"detail": "Could not store the webhook, please retry"}
    assert "secret-body-xyz" not in caplog.text
    assert hook["token"] not in app_log_text(caplog)
    assert f"hook_id={hook['id']}" in app_log_text(caplog)


def test_catcher_recovers_after_a_storage_failure(
    api_client: TestClient,
    db_session: Session,
    hook: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_save = capture_repository.save

    def failing_save(session: Session, capture: Capture, job_factory=None) -> int:
        raise OperationalError("INSERT ...", {}, Exception("db down"))

    monkeypatch.setattr(capture_repository, "save", failing_save)
    assert api_client.post(hook_path(hook), content=b"lost").status_code == 503

    monkeypatch.setattr(capture_repository, "save", original_save)
    assert api_client.post(hook_path(hook), content=b"kept").status_code == 200
    assert only_capture(db_session).body == b"kept"


def test_swagger_schema_has_unique_operations_for_the_webhook_route() -> None:
    methods = set(app.openapi()["paths"]["/hook/{token}"])

    assert methods == {"get", "post", "put", "patch", "delete", "options", "head"}


def test_response_is_json_serialisable_message(
    api_client: TestClient, hook: dict[str, Any]
) -> None:
    response = api_client.post(hook_path(hook), content=b"x")

    assert json.loads(response.text).keys() == {"message", "capture_id"}
