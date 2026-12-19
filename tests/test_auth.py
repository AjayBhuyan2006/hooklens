"""Registration, login, protected routes and CSRF. (Sessions: test_sessions.py,
email verification: test_email_verification.py, Google: test_google_auth.py.)"""

import logging

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlmodel import Session, select

from app.core import security
from app.main import app
from app.models import Hook, User
from tests.conftest import CSRF_HEADERS, OWNER_EMAIL, OWNER_PASSWORD

REGISTER = "/api/auth/register"
LOGIN = "/api/auth/login"
SECRET = "test-only-secret-key-not-for-real-use-0123456789"


def new_client() -> TestClient:
    return TestClient(app, headers=CSRF_HEADERS)


def user_row(engine: Engine, email: str) -> User:
    with Session(engine) as session:
        return session.exec(select(User).where(User.email == email)).one()


# --------------------------------------------------------------------------
# Registration
# --------------------------------------------------------------------------


def verified_login(client: TestClient, email: str = "a@example.com"):
    """Register, confirm the email and return the LOGIN response."""
    from tests.conftest import verify_payload

    assert client.post(REGISTER, json={"email": email, "password": OWNER_PASSWORD}).status_code == 201
    client.post("/api/auth/verify-email", json=verify_payload(email))
    return client.post(LOGIN, json={"email": email, "password": OWNER_PASSWORD})


def test_register_creates_an_unverified_account_and_does_not_sign_in(
    anonymous_client: TestClient, database_engine: Engine
) -> None:
    response = anonymous_client.post(REGISTER, json={"email": "New@Example.com", "password": OWNER_PASSWORD})

    assert response.status_code == 201
    assert response.json() == {"email": "new@example.com", "verification_required": True}  # no hash, no id
    assert "set-cookie" not in response.headers
    assert anonymous_client.get("/api/auth/me").status_code == 401
    user = user_row(database_engine, "new@example.com")
    assert user.email_verified is False and user.email_verified_at is None
    assert user.auth_provider == "password" and user.google_id is None


def test_login_returns_the_user_without_secrets(anonymous_client: TestClient) -> None:
    response = verified_login(anonymous_client)

    body = response.json()
    assert set(body) == {"id", "email", "created_at", "email_verified", "full_name", "sign_in_methods"}
    assert body["email_verified"] is True and body["sign_in_methods"] == ["password"]
    assert anonymous_client.get("/api/auth/me").json()["email"] == "a@example.com"


def test_the_login_cookie_is_httponly_and_samesite(anonymous_client: TestClient) -> None:
    response = verified_login(anonymous_client)

    cookie = response.headers["set-cookie"].lower()
    assert "hooklens_session=" in cookie
    assert "httponly" in cookie
    assert "samesite=lax" in cookie
    assert f"max-age={11 * 86400}" in cookie  # idle period (10 days) plus one day of grace
    assert "secure" not in cookie.replace("samesite", "")  # off for plain-http local development


def test_in_production_mode_the_cookie_is_secure_and_host_prefixed(
    anonymous_client: TestClient, override_settings
) -> None:
    override_settings(auth_cookie_secure=True)

    response = verified_login(anonymous_client)

    cookie = response.headers["set-cookie"]
    assert cookie.startswith("__Host-hooklens_session=")
    assert "Secure" in cookie and "HttpOnly" in cookie and "Path=/" in cookie
    assert "Domain" not in cookie


def test_the_session_token_does_not_appear_in_any_response_body(anonymous_client: TestClient) -> None:
    response = verified_login(anonymous_client)
    token = anonymous_client.cookies.get("hooklens_session")

    assert token and token not in response.text
    assert token not in anonymous_client.get("/api/auth/me").text


def test_the_password_is_stored_as_an_argon2_hash(api_client: TestClient, database_engine: Engine) -> None:
    stored = user_row(database_engine, OWNER_EMAIL).password_hash

    assert stored.startswith("$argon2id$")
    assert OWNER_PASSWORD not in stored
    assert security.verify_password(OWNER_PASSWORD, stored)
    assert not security.verify_password("wrong password!", stored)


def test_the_same_password_gets_a_different_hash_every_time() -> None:
    assert security.hash_password("same password 123") != security.hash_password("same password 123")


def test_hashes_and_passwords_never_appear_in_responses(api_client: TestClient, database_engine: Engine) -> None:
    stored = user_row(database_engine, OWNER_EMAIL).password_hash
    texts = [
        api_client.get("/api/auth/me").text,
        api_client.post(LOGIN, json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD}).text,
        api_client.post(REGISTER, json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD}).text,
    ]
    for text in texts:
        assert stored not in text and "argon2" not in text and OWNER_PASSWORD not in text


def test_duplicate_registration_is_refused(api_client: TestClient, database_engine: Engine) -> None:
    for email in (OWNER_EMAIL, OWNER_EMAIL.upper(), f" {OWNER_EMAIL} "):
        response = api_client.post(REGISTER, json={"email": email, "password": "another password 1"})
        assert response.status_code == 409, email
    with Session(database_engine) as session:
        assert len(session.exec(select(User)).all()) == 1


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "not-an-email", "password": OWNER_PASSWORD},
        {"email": "a@", "password": OWNER_PASSWORD},
        {"email": "", "password": OWNER_PASSWORD},
        {"email": "a@example.com", "password": "tiny-pw1"},
        {"email": "a@example.com", "password": "x" * 129},
        {"email": "a@example.com", "password": " " * 12},
        {"email": "a@example.com", "password": "a@example.com"},
        {"email": "a@example.com"},
        {"email": "a@example.com", "password": OWNER_PASSWORD, "is_active": False},
        {"email": "a@example.com", "password": OWNER_PASSWORD, "id": 99},
    ],
)
def test_invalid_registrations_are_rejected(anonymous_client: TestClient, payload: dict) -> None:
    response = anonymous_client.post(REGISTER, json=payload)

    assert response.status_code == 422
    if "password" in payload and len(payload["password"]) > 3:
        assert payload["password"] not in response.text  # errors never echo the password back


# --------------------------------------------------------------------------
# Login
# --------------------------------------------------------------------------


def test_login_with_the_right_password(api_client: TestClient) -> None:
    client = new_client()

    response = client.post(LOGIN, json={"email": OWNER_EMAIL.upper(), "password": OWNER_PASSWORD})

    assert response.status_code == 200
    assert response.json()["email"] == OWNER_EMAIL
    assert client.get("/api/auth/me").status_code == 200


def test_invalid_credentials_all_look_the_same(api_client: TestClient, database_engine: Engine) -> None:
    with Session(database_engine) as session:
        session.add(User(email="off@example.com", password_hash=security.hash_password("disabled account pw"), is_active=False, email_verified=True))
        session.commit()
    client = new_client()
    attempts = [
        {"email": OWNER_EMAIL, "password": "wrong password!"},  # wrong password
        {"email": "nobody@example.com", "password": OWNER_PASSWORD},  # unknown email
        {"email": "off@example.com", "password": "disabled account pw"},  # right password, disabled
    ]

    responses = [client.post(LOGIN, json=body) for body in attempts]

    assert {r.status_code for r in responses} == {401}
    assert len({r.text for r in responses}) == 1  # identical bodies: no hint which part was wrong
    assert "set-cookie" not in responses[0].headers


def test_an_unknown_email_still_costs_a_password_check(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Otherwise answering fast would reveal which emails have an account."""
    checked: list[str] = []
    real = security.verify_password

    def spy(password: str, password_hash: str) -> bool:
        checked.append(password_hash)
        return real(password, password_hash)

    monkeypatch.setattr(security, "verify_password", spy)
    new_client().post(LOGIN, json={"email": "nobody@example.com", "password": "whatever 12345"})

    assert checked == [security.DUMMY_HASH]


def test_old_hashes_are_upgraded_at_login(api_client: TestClient, database_engine: Engine) -> None:
    from argon2 import PasswordHasher

    weak = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash("upgrade me please")
    with Session(database_engine) as session:
        session.add(User(email="old@example.com", password_hash=weak, email_verified=True))
        session.commit()

    response = new_client().post(LOGIN, json={"email": "old@example.com", "password": "upgrade me please"})

    assert response.status_code == 200
    assert user_row(database_engine, "old@example.com").password_hash != weak


# --------------------------------------------------------------------------
# Protected routes
# --------------------------------------------------------------------------

PROTECTED = [
    ("GET", "/api/auth/me"),
    ("POST", "/api/auth/logout-all"),
    ("GET", "/api/hooks"),
    ("POST", "/api/hooks"),
    ("GET", "/api/hooks/1"),
    ("PATCH", "/api/hooks/1"),
    ("DELETE", "/api/hooks/1"),
    ("PUT", "/api/hooks/1/signing-secret"),
    ("DELETE", "/api/hooks/1/signing-secret"),
    ("GET", "/api/hooks/1/captures"),
    ("GET", "/api/hooks/1/captures/1"),
    ("GET", "/api/hooks/1/captures/1/deliveries"),
    ("GET", "/api/hooks/1/captures/1/jobs"),
    ("GET", "/api/hooks/1/captures/1/replay"),
    ("POST", "/api/hooks/1/captures/1/replay"),
    ("GET", "/api/captures"),
    ("GET", "/api/jobs"),
    ("GET", "/api/jobs/summary"),
    ("POST", "/api/jobs/1/retry"),
    ("GET", "/api/hooks/1/captures/1/curl"),
    ("GET", "/api/analytics/overview"),
    ("GET", "/api/retention"),
    ("PUT", "/api/retention"),
]


@pytest.mark.parametrize(("method", "path"), PROTECTED)
def test_every_api_route_needs_a_login(anonymous_client: TestClient, method: str, path: str) -> None:
    response = anonymous_client.request(method, path, json={} if method in {"POST", "PATCH", "PUT"} else None)

    assert response.status_code == 401, response.text
    assert response.json() == {"detail": "Not authenticated"}


def test_the_protected_list_covers_every_api_route() -> None:
    """Fails when a new /api route is added without being added to PROTECTED."""
    public = {
        ("POST", "/api/auth/register"), ("POST", "/api/auth/login"), ("POST", "/api/auth/logout"),
        ("POST", "/api/auth/verify-email"), ("POST", "/api/auth/resend-verification"),
        ("POST", "/api/auth/forgot-password"), ("POST", "/api/auth/reset-password"),
        ("GET", "/api/auth/providers"), ("GET", "/api/auth/google/login"), ("GET", "/api/auth/google/callback"),
    }  # fmt: skip
    seen = set()
    for path, operations in app.openapi()["paths"].items():
        if not path.startswith("/api/"):
            continue
        for method in operations:
            normalized = path.replace("{hook_id}", "1").replace("{capture_id}", "1").replace("{job_id}", "1")
            seen.add((method.upper(), normalized))
    assert seen - public == set(PROTECTED)


def test_the_webhook_receiver_and_health_stay_public(anonymous_client: TestClient, api_client: TestClient) -> None:
    hook = api_client.post("/api/hooks", json={"name": "public"}).json()

    assert anonymous_client.get("/health").status_code == 200
    # A different client, no cookie, and no CSRF header: senders are servers.
    sender = TestClient(app)
    assert sender.post(f"/hook/{hook['token']}", json={"a": 1}).status_code == 200


def test_a_new_hook_belongs_to_its_creator(api_client: TestClient, database_engine: Engine) -> None:
    hook = api_client.post("/api/hooks", json={"name": "mine"}).json()

    with Session(database_engine) as session:
        assert session.get(Hook, hook["id"]).user_id == api_client.user["id"]


# --------------------------------------------------------------------------
# CSRF header
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [("POST", "/api/hooks"), ("POST", "/api/auth/login"), ("POST", "/api/auth/logout"), ("DELETE", "/api/hooks/1")],
)
def test_state_changing_requests_need_the_csrf_header(api_client: TestClient, method: str, path: str) -> None:
    plain = TestClient(app)  # same cookie, but a "foreign page" cannot add the header
    plain.cookies.update(api_client.cookies)

    response = plain.request(method, path, json={})

    assert response.status_code == 403
    assert "X-Requested-By" in response.json()["detail"]


def test_a_wrong_csrf_value_is_refused(api_client: TestClient) -> None:
    response = api_client.post("/api/hooks", json={}, headers={"X-Requested-By": "evil"})

    assert response.status_code == 403


def test_reading_does_not_need_the_csrf_header(api_client: TestClient) -> None:
    plain = TestClient(app)
    plain.cookies.update(api_client.cookies)

    assert plain.get("/api/hooks").status_code == 200


def test_login_does_not_log_the_password_or_the_token(
    anonymous_client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        from tests.conftest import verify_payload

        anonymous_client.post(REGISTER, json={"email": "log@example.com", "password": "a very secret phrase"})
        payload = verify_payload("log@example.com")
        anonymous_client.post("/api/auth/verify-email", json=payload)
        anonymous_client.post(LOGIN, json={"email": "log@example.com", "password": "a very secret phrase"})
        anonymous_client.post(LOGIN, json={"email": "log@example.com", "password": "bad guess 123456"})
        token = anonymous_client.cookies.get("hooklens_session")

    assert "a very secret phrase" not in caplog.text
    assert "bad guess 123456" not in caplog.text
    assert token and token not in caplog.text
    # (the code itself is only 4 digits, so look for the sentence that carries it)
    assert "verification code is" not in caplog.text and "log@example.com" not in caplog.text
