"""Phase 8: browser security headers, request size limits, error responses,
and "nothing secret ever leaves in a response or a log line"."""

import json
import logging

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlmodel import Session
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from app.core.middleware import SecurityHeadersMiddleware
from app.database.connection import get_session
from app.main import app
from app.models import Capture
from tests.conftest import CSRF_HEADERS, OWNER_PASSWORD
from tests.relay_support import SECRET_VALUE, Relay, make_hook, send

DASHBOARD = "http://localhost:5173"


# --------------------------------------------------------------------------
# Headers
# --------------------------------------------------------------------------


def test_api_responses_carry_the_protective_headers(api_client: TestClient) -> None:
    response = api_client.get("/api/hooks")

    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "default-src 'none'" in response.headers["content-security-policy"]
    assert response.headers["cache-control"] == "no-store"
    assert "strict-transport-security" not in response.headers  # plain http in development


def test_error_responses_carry_them_too(anonymous_client: TestClient) -> None:
    response = anonymous_client.get("/api/hooks")

    assert response.status_code == 401
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"


def test_the_interactive_docs_are_not_blocked_by_the_strict_csp(client: TestClient) -> None:
    docs = client.get("/docs")

    assert docs.status_code == 200
    assert "content-security-policy" not in docs.headers
    assert docs.headers["x-content-type-options"] == "nosniff"


def test_hsts_is_added_only_when_enabled() -> None:
    def build(hsts: bool) -> TestClient:
        inner = Starlette(routes=[Route("/", lambda request: PlainTextResponse("ok"))])
        inner.add_middleware(SecurityHeadersMiddleware, hsts=hsts)
        return TestClient(inner)

    assert "max-age=" in build(True).get("/").headers["strict-transport-security"]
    assert "strict-transport-security" not in build(False).get("/").headers


# --------------------------------------------------------------------------
# CORS with cookies
# --------------------------------------------------------------------------


def test_credentials_are_allowed_only_for_the_listed_origin(client: TestClient) -> None:
    good = client.get("/health", headers={"Origin": DASHBOARD})
    bad = client.get("/health", headers={"Origin": "https://evil.example"})

    assert good.headers["access-control-allow-origin"] == DASHBOARD  # never "*"
    assert good.headers["access-control-allow-credentials"] == "true"
    # Without a matching allow-origin the browser refuses to expose the response,
    # whatever the credentials header says.
    assert "access-control-allow-origin" not in bad.headers


def test_a_preflight_may_only_ask_for_the_headers_the_dashboard_uses(client: TestClient) -> None:
    allowed = client.options(
        "/api/hooks",
        headers={"Origin": DASHBOARD, "Access-Control-Request-Method": "POST",
                 "Access-Control-Request-Headers": "content-type, x-requested-by"},
    )
    refused = client.options(
        "/api/hooks",
        headers={"Origin": DASHBOARD, "Access-Control-Request-Method": "POST",
                 "Access-Control-Request-Headers": "authorization, x-evil"},
    )

    assert allowed.status_code == 200
    assert refused.status_code == 400


# --------------------------------------------------------------------------
# CSRF header
# --------------------------------------------------------------------------


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_changing_requests_without_the_header_are_refused(api_client: TestClient, method: str) -> None:
    bare = TestClient(app)
    bare.cookies.update(api_client.cookies)  # a browser would send the cookie on its own

    response = bare.request(method, "/api/hooks/1")

    assert response.status_code == 403
    assert "X-Requested-By" in response.json()["detail"]


def test_reading_needs_no_csrf_header_and_a_wrong_value_is_refused(api_client: TestClient) -> None:
    bare = TestClient(app)
    bare.cookies.update(api_client.cookies)

    assert bare.get("/api/hooks").status_code == 200
    assert bare.post("/api/hooks", json={}, headers={"X-Requested-By": "something-else"}).status_code == 403


def test_a_cross_site_form_post_cannot_create_hooks(api_client: TestClient) -> None:
    """A forged form (no custom header possible) with the victim's cookie."""
    forged = TestClient(app)
    forged.cookies.update(api_client.cookies)

    response = forged.post("/api/hooks", data={"name": "evil"}, headers={"Origin": "https://evil.example"})

    assert response.status_code == 403
    assert api_client.get("/api/hooks").json() == []


def test_webhooks_do_not_need_the_csrf_header(api_client: TestClient) -> None:
    hook = make_hook(api_client, relay_url=None)

    assert TestClient(app).post(f"/hook/{hook['token']}", json={}).status_code == 200


# --------------------------------------------------------------------------
# Size limits
# --------------------------------------------------------------------------


def test_an_oversized_api_body_is_refused(api_client: TestClient) -> None:
    response = api_client.post("/api/hooks", content=b"x" * 70_000, headers={"Content-Type": "application/json"})

    assert response.status_code == 413


def test_an_oversized_chunked_api_body_is_refused_too(api_client: TestClient) -> None:
    def chunks():  # no Content-Length: the size is only known by counting
        for _ in range(80):
            yield b"x" * 1000

    response = api_client.post("/api/hooks", content=chunks(), headers={"Content-Type": "application/json"})

    assert response.status_code == 413


def test_a_normal_api_body_still_works(api_client: TestClient) -> None:
    assert api_client.post("/api/hooks", json={"name": "ok"}).status_code == 201


def test_the_webhook_receiver_keeps_its_own_larger_limit(api_client: TestClient) -> None:
    hook = make_hook(api_client, relay_url=None)

    # More than the 64 KiB API limit, less than MAX_BODY_BYTES.
    assert api_client.post(f"/hook/{hook['token']}", content=b"y" * 200_000).status_code == 200


# --------------------------------------------------------------------------
# Error responses
# --------------------------------------------------------------------------


def test_unexpected_errors_return_a_generic_message(api_client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    def broken():
        raise RuntimeError("password=hunter2 host=10.0.0.5 /srv/secret/path.py")

    app.dependency_overrides[get_session] = broken
    try:
        with TestClient(app, headers=CSRF_HEADERS, raise_server_exceptions=False) as crashing:
            with caplog.at_level(logging.DEBUG):
                response = crashing.get("/api/hooks")
    finally:
        app.dependency_overrides.pop(get_session, None)

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
    assert "hunter2" not in response.text and "10.0.0.5" not in response.text
    ours = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("app"))
    assert "hunter2" not in ours  # only the exception type is logged


def test_validation_errors_do_not_echo_what_was_sent(api_client: TestClient) -> None:
    response = api_client.post("/api/hooks", json={"name": "x" * 500, "relay_url": "http://u:pw-secret-1@x.test/"})

    assert response.status_code == 422
    assert "pw-secret-1" not in response.text
    assert all("input" not in item and "ctx" not in item for item in response.json()["detail"])


def test_unknown_routes_and_methods_leak_nothing(api_client: TestClient) -> None:
    assert api_client.get("/api/nope").status_code == 404
    assert api_client.get("/.env").status_code == 404
    assert api_client.get("/api/hooks/abc").status_code == 422


# --------------------------------------------------------------------------
# Nothing secret in responses
# --------------------------------------------------------------------------


FORBIDDEN_KEYS = {"password", "password_hash", "signing_secret_encrypted", "relay_secrets", "user_id"}


def all_keys(value, found=None):
    found = set() if found is None else found
    if isinstance(value, dict):
        for key, inner in value.items():
            found.add(key)
            all_keys(inner, found)
    elif isinstance(value, list):
        for inner in value:
            all_keys(inner, found)
    return found


def test_no_response_contains_a_secret_field(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    api_client.put(f"/api/hooks/{hook['id']}/signing-secret")
    capture_id = send(api_client, hook, json={"a": 1}, headers={"Authorization": SECRET_VALUE}).json()["capture_id"]
    api_client.post(f"/api/hooks/{hook['id']}/captures/{capture_id}/replay")
    relay.drain()
    base = f"/api/hooks/{hook['id']}"

    responses = [
        api_client.get("/api/auth/me"), api_client.get("/api/hooks"), api_client.get(base),
        api_client.get(f"{base}/captures"), api_client.get(f"{base}/captures/{capture_id}"),
        api_client.get(f"{base}/captures/{capture_id}/deliveries"), api_client.get(f"{base}/captures/{capture_id}/jobs"),
        api_client.get(f"{base}/captures/{capture_id}/replay"), api_client.get("/api/captures"),
        api_client.get("/api/jobs"), api_client.get("/api/jobs/summary"),
        api_client.delete(f"{base}/signing-secret"),
    ]

    for response in responses:
        assert response.status_code == 200, response.request.url
        assert not (all_keys(response.json()) & FORBIDDEN_KEYS), response.request.url
        assert SECRET_VALUE not in response.text and OWNER_PASSWORD not in response.text


def test_sensitive_headers_are_redacted_in_captures(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    capture_id = send(
        api_client, hook, json={}, headers={"Authorization": SECRET_VALUE, "X-Api-Key": "key-123", "Cookie": "sid=abc"}
    ).json()["capture_id"]

    stored = api_client.get(f"/api/hooks/{hook['id']}/captures/{capture_id}").json()

    assert SECRET_VALUE not in json.dumps(stored) and "key-123" not in json.dumps(stored)
    assert stored["headers"]["authorization"] == "[REDACTED]"


def test_the_dashboard_session_cookie_is_not_captured_or_forwarded(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    """A browser signed in to the dashboard sends its cookie to every URL on
    the same host, including hook URLs. That cookie is a login."""
    hook = make_hook(api_client)
    token = api_client.cookies.get("hooklens_session")
    assert token

    capture_id = send(
        api_client, hook, json={}, headers={"Cookie": f"hooklens_session={token}; theme=dark"}
    ).json()["capture_id"]

    with Session(database_engine) as session:
        capture = session.get(Capture, capture_id)
        assert token not in json.dumps(capture.headers)
        assert token not in (capture.relay_secrets or "")
    assert token not in api_client.get(f"/api/hooks/{hook['id']}/captures/{capture_id}").text
    forwarded = relay.requests[-1].headers.get("cookie", "")
    assert token not in forwarded and "hooklens_session" not in forwarded
    assert forwarded == "theme=dark"  # other cookies still pass through to the destination


def test_a_request_with_only_the_session_cookie_forwards_no_cookie_header(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client)
    token = api_client.cookies.get("hooklens_session")

    send(api_client, hook, json={}, headers={"Cookie": f"hooklens_session={token}"})

    assert "cookie" not in relay.requests[-1].headers


def test_the_worker_does_not_log_destination_urls_or_secret_values(
    api_client: TestClient, relay: Relay, caplog: pytest.LogCaptureFixture
) -> None:
    hook = make_hook(api_client)

    with caplog.at_level(logging.DEBUG):
        send(api_client, hook, json={"card": "4242"}, headers={"Authorization": SECRET_VALUE})

    ours = "\n".join(r.getMessage() for r in caplog.records if not r.name.startswith(("httpx", "httpcore")))
    assert SECRET_VALUE not in ours and "4242" not in ours and hook["token"] not in ours


def test_login_failures_do_not_log_the_password_or_email(
    anonymous_client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        anonymous_client.post("/api/auth/login", json={"email": "who@example.com", "password": "hunter2-hunter2"})

    ours = "\n".join(r.getMessage() for r in caplog.records if not r.name.startswith(("httpx", "httpcore")))
    assert "hunter2" not in ours and "who@example.com" not in ours


def test_swagger_ui_is_told_to_send_the_csrf_header(client: TestClient) -> None:
    """Without this, "Try it out" in /docs would be refused with 403."""
    paths = client.get("/openapi.json").json()["paths"]

    for path, method in [("/api/hooks", "post"), ("/api/auth/login", "post"), ("/api/jobs", "get")]:
        parameters = paths[path][method]["parameters"]
        header = next(p for p in parameters if p["name"] == "X-Requested-By")
        assert header["in"] == "header" and header["schema"]["default"] == "hooklens"
    assert not any(p["name"] == "X-Requested-By" for p in paths["/hook/{token}"]["post"].get("parameters", []))
