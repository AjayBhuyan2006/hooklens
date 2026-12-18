"""Sign in with Google, with Google replaced by a test double.

No request ever reaches Google: the token endpoint is an httpx MockTransport and
the signing key is a locally generated RSA key. These tests prove OUR side of
the flow (state, nonce, PKCE, token checks, account linking). They cannot prove
that the Google Cloud Console is configured correctly; that needs real credentials.
"""

import json
import logging
import time
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlmodel import Session, select

from app.core import security
from app.main import app
from app.models import AuthSession, User
from app.services import google_oauth_service as google
from tests.conftest import CSRF_HEADERS, OWNER_PASSWORD, verification_token_for

CLIENT_ID = "test-client.apps.googleusercontent.com"
CLIENT_SECRET = "test-google-secret-value"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
FRONTEND = "http://localhost:5173"


class FakeGoogle:
    """What Google would answer, and a record of what we sent it."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.status = 200
        self.claims: dict = {}
        self.signing_key = KEY
        self.omit_id_token = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.status != 200:
            return httpx.Response(self.status, json={"error": "invalid_grant"})
        body = {"access_token": "irrelevant"}
        if not self.omit_id_token:
            body["id_token"] = jwt.encode(self.claims, self.signing_key, algorithm="RS256")
        return httpx.Response(200, json=body)

    @property
    def sent(self) -> dict:
        return {k: v[0] for k, v in parse_qs(self.requests[-1].content.decode()).items()}


@pytest.fixture
def fake_google(monkeypatch, override_settings) -> FakeGoogle:
    fake = FakeGoogle()
    monkeypatch.setattr(
        google, "_http_client", lambda: httpx.Client(transport=httpx.MockTransport(fake.handler), follow_redirects=False)
    )
    monkeypatch.setattr(google, "_signing_key", lambda token: KEY.public_key())
    override_settings(
        google_client_id=CLIENT_ID,
        google_client_secret=CLIENT_SECRET,
        google_redirect_uri="http://localhost:8000/api/auth/google/callback",
        frontend_base_url=FRONTEND,
    )
    return fake


def id_claims(sub="google-sub-1", email="person@example.com", nonce="", **extra) -> dict:
    now = int(time.time())
    claims = {
        "iss": "https://accounts.google.com",
        "aud": CLIENT_ID,
        "sub": sub,
        "email": email,
        "email_verified": True,
        "name": "Pat Person",
        "iat": now,
        "exp": now + 3600,
        "nonce": nonce,
    }
    claims.update(extra)
    return {k: v for k, v in claims.items() if v is not None}


def start(client: TestClient) -> tuple[dict, str]:
    """Press 'Continue with Google'. Returns (query sent to Google, our state)."""
    response = client.get("/api/auth/google/login", follow_redirects=False)
    assert response.status_code == 302
    query = {k: v[0] for k, v in parse_qs(urlparse(response.headers["location"]).query).items()}
    return query, query["state"]


def sign_in_with(client: TestClient, fake: FakeGoogle, **claim_changes):
    """Run the whole round trip and return the callback response."""
    query, state = start(client)
    fake.claims = id_claims(nonce=query["nonce"], **claim_changes)
    return client.get("/api/auth/google/callback", params={"code": "auth-code", "state": state}, follow_redirects=False)


def users(engine: Engine) -> list[User]:
    with Session(engine) as session:
        return list(session.exec(select(User).order_by(User.id)).all())


def location(response) -> str:
    return response.headers["location"]


# ------------------------------------------------------------------ availability


def test_providers_reports_google_as_off_when_not_configured(anonymous_client) -> None:
    assert anonymous_client.get("/api/auth/providers").json() == {"google": False}
    assert anonymous_client.get("/api/auth/google/login", follow_redirects=False).status_code == 404
    assert anonymous_client.get("/api/auth/google/callback", follow_redirects=False).status_code == 404


def test_providers_reports_google_as_on_when_configured(anonymous_client, fake_google) -> None:
    assert anonymous_client.get("/api/auth/providers").json() == {"google": True}


def test_a_client_id_without_a_secret_does_not_enable_google(anonymous_client, override_settings) -> None:
    override_settings(google_client_id=CLIENT_ID, google_client_secret=None)
    assert anonymous_client.get("/api/auth/providers").json() == {"google": False}


# ------------------------------------------------------------------ the redirect


def test_login_redirects_to_google_with_state_nonce_and_pkce(anonymous_client, fake_google) -> None:
    response = anonymous_client.get("/api/auth/google/login", follow_redirects=False)
    url = urlparse(response.headers["location"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == google.AUTHORIZATION_URL
    query = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert query["client_id"] == CLIENT_ID
    assert query["redirect_uri"] == "http://localhost:8000/api/auth/google/callback"
    assert query["response_type"] == "code"
    assert set(query["scope"].split()) == {"openid", "email", "profile"}
    assert query["code_challenge_method"] == "S256"
    assert len(query["state"]) >= 24 and len(query["nonce"]) >= 24 and len(query["code_challenge"]) >= 40
    assert "client_secret" not in query and CLIENT_SECRET not in response.headers["location"]


def test_each_login_uses_fresh_random_values(anonymous_client, fake_google) -> None:
    first, _ = start(anonymous_client)
    second, _ = start(anonymous_client)
    assert first["state"] != second["state"] and first["nonce"] != second["nonce"]
    assert first["code_challenge"] != second["code_challenge"]


def test_the_state_cookie_is_signed_httponly_and_short_lived(anonymous_client, fake_google) -> None:
    response = anonymous_client.get("/api/auth/google/login", follow_redirects=False)
    header = response.headers["set-cookie"]
    assert header.startswith("hooklens_oauth=")
    assert "HttpOnly" in header and "SameSite=lax" in header and "Max-Age=600" in header
    value = response.cookies.get("hooklens_oauth")
    saved = security.read_oauth_state(value, secret=_secret())
    assert saved is not None and set(saved) >= {"state", "nonce", "cv"}
    assert security.read_oauth_state(value + "tamper", secret=_secret()) is None


def _secret() -> str:
    from app.core.config import get_settings

    return app.dependency_overrides.get(get_settings, get_settings)().auth_secret_key


def test_pkce_challenge_matches_the_verifier_sent_to_google(anonymous_client, fake_google) -> None:
    query, state = start(anonymous_client)
    fake_google.claims = id_claims(nonce=query["nonce"])
    anonymous_client.get("/api/auth/google/callback", params={"code": "c", "state": state}, follow_redirects=False)
    assert google._challenge(fake_google.sent["code_verifier"]) == query["code_challenge"]


# ----------------------------------------------------------------- new accounts


def test_first_google_sign_in_creates_a_verified_google_account(anonymous_client, fake_google, clean_database) -> None:
    response = sign_in_with(anonymous_client, fake_google)
    assert response.status_code == 302 and location(response) == f"{FRONTEND}/"
    (user,) = users(clean_database)
    assert user.email == "person@example.com"
    assert user.google_id == "google-sub-1"
    assert user.auth_provider == "google"
    assert user.password_hash is None
    assert user.email_verified is True and user.email_verified_at is not None
    assert user.full_name == "Pat Person"
    me = anonymous_client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["sign_in_methods"] == ["google"]


def test_the_session_cookie_is_the_normal_secure_one(anonymous_client, fake_google, clean_database) -> None:
    response = sign_in_with(anonymous_client, fake_google)
    cookies = response.headers.get_list("set-cookie")
    session_cookie = next(c for c in cookies if c.startswith("hooklens_session="))
    assert "HttpOnly" in session_cookie and "SameSite" in session_cookie and "Max-Age=" in session_cookie
    assert any(c.startswith("hooklens_oauth=") and "Max-Age=0" in c for c in cookies)  # state cookie cleared
    with Session(clean_database) as session:
        assert len(session.exec(select(AuthSession)).all()) == 1


def test_the_code_is_exchanged_server_side_with_the_secret(anonymous_client, fake_google) -> None:
    sign_in_with(anonymous_client, fake_google)
    request = fake_google.requests[-1]
    assert str(request.url) == google.TOKEN_URL and request.method == "POST"
    sent = fake_google.sent
    assert sent["client_secret"] == CLIENT_SECRET and sent["code"] == "auth-code"
    assert sent["grant_type"] == "authorization_code"
    assert sent["redirect_uri"] == "http://localhost:8000/api/auth/google/callback"


def test_a_returning_google_user_is_not_duplicated(anonymous_client, fake_google, clean_database) -> None:
    sign_in_with(anonymous_client, fake_google)
    anonymous_client.post("/api/auth/logout")
    second = sign_in_with(anonymous_client, fake_google)
    assert location(second) == f"{FRONTEND}/"
    assert len(users(clean_database)) == 1


def test_the_google_id_not_the_email_identifies_a_returning_user(anonymous_client, fake_google, clean_database) -> None:
    sign_in_with(anonymous_client, fake_google, email="old@example.com")
    anonymous_client.post("/api/auth/logout")
    sign_in_with(anonymous_client, fake_google, email="renamed@example.com")  # same sub
    (user,) = users(clean_database)
    assert user.email == "old@example.com"


def test_the_google_id_is_unique_in_the_database(clean_database) -> None:
    from sqlalchemy.exc import IntegrityError

    with Session(clean_database) as session:
        session.add(User(email="a@example.com", auth_provider="google", google_id="same", email_verified=True))
        session.commit()
        session.add(User(email="b@example.com", auth_provider="google", google_id="same", email_verified=True))
        with pytest.raises(IntegrityError):
            session.commit()


def test_email_case_does_not_create_a_second_account(anonymous_client, fake_google, clean_database) -> None:
    sign_in_with(anonymous_client, fake_google, sub="s1", email="Person@Example.com")
    anonymous_client.post("/api/auth/logout")
    sign_in_with(anonymous_client, fake_google, sub="s1", email="person@example.com")
    assert len(users(clean_database)) == 1


# ----------------------------------------------------------------- linking


def test_google_links_to_an_existing_verified_password_account(anonymous_client, fake_google, clean_database) -> None:
    anonymous_client.post("/api/auth/register", json={"email": "person@example.com", "password": OWNER_PASSWORD})
    anonymous_client.post("/api/auth/verify-email", json={"token": verification_token_for("person@example.com")})
    response = sign_in_with(anonymous_client, fake_google)
    assert location(response) == f"{FRONTEND}/"
    (user,) = users(clean_database)
    assert user.google_id == "google-sub-1"
    assert user.password_hash is not None  # a verified owner keeps their password
    assert anonymous_client.get("/api/auth/me").json()["sign_in_methods"] == ["password", "google"]
    anonymous_client.post("/api/auth/logout")
    login = anonymous_client.post("/api/auth/login", json={"email": "person@example.com", "password": OWNER_PASSWORD})
    assert login.status_code == 200


def test_linking_an_unverified_password_account_removes_the_password(anonymous_client, fake_google, clean_database) -> None:
    """Someone registered the victim's address and never proved they own it.
    When the real owner signs in with Google, that password must stop working."""
    anonymous_client.post("/api/auth/register", json={"email": "person@example.com", "password": "attacker password 1"})
    response = sign_in_with(anonymous_client, fake_google)
    assert location(response) == f"{FRONTEND}/"
    (user,) = users(clean_database)
    assert user.password_hash is None
    assert user.email_verified is True
    anonymous_client.post("/api/auth/logout")
    attempt = anonymous_client.post(
        "/api/auth/login", json={"email": "person@example.com", "password": "attacker password 1"}
    )
    assert attempt.status_code == 401


def test_a_grandfathered_account_links_and_keeps_its_password(anonymous_client, fake_google, clean_database) -> None:
    with Session(clean_database) as session:
        session.add(
            User(
                email="person@example.com",
                password_hash=security.hash_password(OWNER_PASSWORD),
                email_verified=True,
                email_verified_at=None,
            )
        )
        session.commit()
    sign_in_with(anonymous_client, fake_google)
    (user,) = users(clean_database)
    assert user.google_id and user.password_hash


def test_an_email_tied_to_another_google_account_is_not_taken_over(anonymous_client, fake_google, clean_database) -> None:
    sign_in_with(anonymous_client, fake_google, sub="first")
    anonymous_client.post("/api/auth/logout")
    response = sign_in_with(anonymous_client, fake_google, sub="second")  # same email, different Google account
    assert location(response) == f"{FRONTEND}/login?error=account_conflict"
    assert anonymous_client.get("/api/auth/me").status_code == 401
    assert [u.google_id for u in users(clean_database)] == ["first"]


def test_a_google_only_account_cannot_sign_in_with_a_password(anonymous_client, fake_google) -> None:
    sign_in_with(anonymous_client, fake_google)
    anonymous_client.post("/api/auth/logout")
    for password in (OWNER_PASSWORD, "", "anything at all 123"):
        response = anonymous_client.post("/api/auth/login", json={"email": "person@example.com", "password": password})
        assert response.status_code in (401, 422)
        assert response.status_code != 403


def test_a_disabled_account_cannot_sign_in_with_google(anonymous_client, fake_google, clean_database) -> None:
    sign_in_with(anonymous_client, fake_google)
    anonymous_client.post("/api/auth/logout")
    with Session(clean_database) as session:
        user = session.exec(select(User)).one()
        user.is_active = False
        session.add(user)
        session.commit()
    response = sign_in_with(anonymous_client, fake_google)
    assert location(response) == f"{FRONTEND}/login?error=account_disabled"
    assert anonymous_client.get("/api/auth/me").status_code == 401


# ------------------------------------------------------------------ rejections


def failed(response, reason: str) -> bool:
    return response.status_code == 302 and location(response) == f"{FRONTEND}/login?error={reason}"


def test_the_person_cancelling_on_google_is_handled(anonymous_client, fake_google) -> None:
    start(anonymous_client)
    response = anonymous_client.get(
        "/api/auth/google/callback", params={"error": "access_denied"}, follow_redirects=False
    )
    assert failed(response, "google_denied")


def test_a_callback_without_code_or_state_fails(anonymous_client, fake_google) -> None:
    start(anonymous_client)
    assert failed(anonymous_client.get("/api/auth/google/callback", follow_redirects=False), "google_failed")


def test_a_wrong_state_is_refused_and_nothing_is_sent_to_google(anonymous_client, fake_google, clean_database) -> None:
    start(anonymous_client)
    response = anonymous_client.get(
        "/api/auth/google/callback", params={"code": "c", "state": "forged"}, follow_redirects=False
    )
    assert failed(response, "google_failed")
    assert fake_google.requests == []
    assert users(clean_database) == []


def test_a_callback_from_a_browser_that_never_started_the_flow_is_refused(
    anonymous_client, fake_google, clean_database
) -> None:
    """Login CSRF: an attacker's code and state, delivered to a victim's browser."""
    attacker = TestClient(app, headers=CSRF_HEADERS)
    _, state = start(attacker)
    response = anonymous_client.get(  # the victim has no state cookie
        "/api/auth/google/callback", params={"code": "c", "state": state}, follow_redirects=False
    )
    assert failed(response, "google_failed")
    assert users(clean_database) == []


def test_an_expired_state_cookie_is_refused(anonymous_client, fake_google, monkeypatch) -> None:
    query, state = start(anonymous_client)
    expired = security.sign_oauth_state({"state": state, "nonce": "n", "cv": "v"}, secret=_secret(), seconds=-5)
    anonymous_client.cookies.set("hooklens_oauth", expired)
    fake_google.claims = id_claims(nonce="n")
    response = anonymous_client.get(
        "/api/auth/google/callback", params={"code": "c", "state": state}, follow_redirects=False
    )
    assert failed(response, "google_failed")


def test_the_state_can_only_be_used_once_per_browser_flow(anonymous_client, fake_google) -> None:
    query, state = start(anonymous_client)
    fake_google.claims = id_claims(nonce=query["nonce"])
    first = anonymous_client.get("/api/auth/google/callback", params={"code": "c", "state": state}, follow_redirects=False)
    assert location(first) == f"{FRONTEND}/"
    again = anonymous_client.get("/api/auth/google/callback", params={"code": "c", "state": state}, follow_redirects=False)
    assert failed(again, "google_failed")  # the cookie was cleared


def test_a_token_endpoint_failure_is_handled(anonymous_client, fake_google, clean_database) -> None:
    fake_google.status = 400
    query, state = start(anonymous_client)
    response = anonymous_client.get(
        "/api/auth/google/callback", params={"code": "c", "state": state}, follow_redirects=False
    )
    assert failed(response, "google_failed")
    assert users(clean_database) == []


def test_a_response_without_an_id_token_is_refused(anonymous_client, fake_google) -> None:
    fake_google.omit_id_token = True
    query, state = start(anonymous_client)
    response = anonymous_client.get(
        "/api/auth/google/callback", params={"code": "c", "state": state}, follow_redirects=False
    )
    assert failed(response, "google_failed")


def test_a_network_error_is_handled(anonymous_client, fake_google, monkeypatch) -> None:
    def broken(request):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(
        google, "_http_client", lambda: httpx.Client(transport=httpx.MockTransport(broken), follow_redirects=False)
    )
    query, state = start(anonymous_client)
    response = anonymous_client.get(
        "/api/auth/google/callback", params={"code": "c", "state": state}, follow_redirects=False
    )
    assert failed(response, "google_failed")


@pytest.mark.parametrize(
    "changes",
    [
        {"nonce": "somebody-elses-nonce"},
        {"aud": "another-app.apps.googleusercontent.com"},
        {"iss": "https://evil.example.com"},
        {"exp": int(time.time()) - 900},
        {"sub": None},
        {"nonce": None},
    ],
    ids=["nonce", "audience", "issuer", "expired", "no-sub", "no-nonce"],
)
def test_an_invalid_id_token_is_refused(anonymous_client, fake_google, clean_database, changes) -> None:
    query, state = start(anonymous_client)
    claims = id_claims(nonce=query["nonce"])
    claims.update(changes)
    fake_google.claims = {k: v for k, v in claims.items() if v is not None}
    response = anonymous_client.get(
        "/api/auth/google/callback", params={"code": "c", "state": state}, follow_redirects=False
    )
    assert failed(response, "google_failed")
    assert users(clean_database) == []
    assert anonymous_client.get("/api/auth/me").status_code == 401


def test_a_token_signed_with_the_wrong_key_is_refused(anonymous_client, fake_google, clean_database) -> None:
    fake_google.signing_key = OTHER_KEY
    response = sign_in_with(anonymous_client, fake_google)
    assert failed(response, "google_failed")
    assert users(clean_database) == []


def test_an_unsigned_token_is_refused(anonymous_client, fake_google, monkeypatch, clean_database) -> None:
    query, state = start(anonymous_client)
    forged = jwt.encode(id_claims(nonce=query["nonce"]), key="", algorithm="none")
    monkeypatch.setattr(
        google,
        "_http_client",
        lambda: httpx.Client(
            transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"id_token": forged})),
            follow_redirects=False,
        ),
    )
    response = anonymous_client.get(
        "/api/auth/google/callback", params={"code": "c", "state": state}, follow_redirects=False
    )
    assert failed(response, "google_failed")
    assert users(clean_database) == []


@pytest.mark.parametrize("verified", [False, None, "false"])
def test_an_unverified_google_email_is_refused(anonymous_client, fake_google, clean_database, verified) -> None:
    response = sign_in_with(anonymous_client, fake_google, email_verified=verified)
    assert failed(response, "google_unverified_email")
    assert users(clean_database) == []


def test_the_string_true_is_accepted_for_email_verified(anonymous_client, fake_google, clean_database) -> None:
    response = sign_in_with(anonymous_client, fake_google, email_verified="true")
    assert location(response) == f"{FRONTEND}/"


def test_a_token_without_an_email_is_refused(anonymous_client, fake_google, clean_database) -> None:
    response = sign_in_with(anonymous_client, fake_google, email=None)
    assert failed(response, "google_unverified_email")


# ----------------------------------------------------------------- hygiene


def test_secrets_and_personal_data_are_not_logged(anonymous_client, fake_google, caplog) -> None:
    with caplog.at_level(logging.DEBUG):
        sign_in_with(anonymous_client, fake_google)
    # Only HookLens's own loggers: the test client's httpx logs its own requests.
    text = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("hooklens"))
    for secret in (CLIENT_SECRET, "person@example.com", "google-sub-1", "auth-code", "Pat Person"):
        assert secret not in text
    assert "Google sign-in: created" in text


def test_google_endpoints_are_rate_limited(anonymous_client, fake_google, override_settings) -> None:
    override_settings(
        google_client_id=CLIENT_ID,
        google_client_secret=CLIENT_SECRET,
        rate_limit_enabled=True,
        rate_limit_google_ip="2/300",
    )
    codes = [anonymous_client.get("/api/auth/google/login", follow_redirects=False).status_code for _ in range(3)]
    assert codes == [302, 302, 429]


def test_the_secret_is_never_part_of_any_response(anonymous_client, fake_google) -> None:
    response = sign_in_with(anonymous_client, fake_google)
    assert CLIENT_SECRET not in response.text and CLIENT_SECRET not in json.dumps(dict(response.headers))
    assert CLIENT_SECRET not in anonymous_client.get("/api/auth/providers").text


def test_the_login_page_cannot_be_used_as_an_open_redirect(anonymous_client, fake_google) -> None:
    """Every redirect target is built from FRONTEND_BASE_URL, never from the request."""
    _, state = start(anonymous_client)
    response = anonymous_client.get(
        "/api/auth/google/callback",
        params={"error": "x", "state": state, "redirect": "https://evil.example.com", "next": "https://evil.example.com"},
        follow_redirects=False,
    )
    assert location(response).startswith(FRONTEND + "/")


def test_a_failure_is_logged_with_a_reason_but_no_secrets(anonymous_client, fake_google, caplog) -> None:
    """Without this the only symptom is a vague message in the browser."""
    fake_google.status = 400  # the stub answers {"error": "invalid_grant"}
    query, state = start(anonymous_client)
    with caplog.at_level(logging.WARNING):
        anonymous_client.get("/api/auth/google/callback", params={"code": "auth-code", "state": state}, follow_redirects=False)
    text = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("hooklens"))
    assert "token_endpoint_400_invalid_grant" in text
    for secret in (CLIENT_SECRET, "auth-code", state):
        assert secret not in text


def test_a_missing_state_cookie_is_named_in_the_log(anonymous_client, fake_google, caplog) -> None:
    with caplog.at_level(logging.WARNING):
        anonymous_client.get("/api/auth/google/callback", params={"code": "c", "state": "s"}, follow_redirects=False)
    assert "state_cookie_missing_expired_or_different" in caplog.text


def test_a_slightly_wrong_computer_clock_is_tolerated(anonymous_client, fake_google, clean_database) -> None:
    """Google's token says it was issued 2 minutes 'in the future' when this PC's clock runs behind."""
    now = int(time.time())
    response = sign_in_with(anonymous_client, fake_google, iat=now + 120, nbf=now + 120)
    assert location(response) == f"{FRONTEND}/"


def test_a_token_issued_far_in_the_future_is_still_refused(anonymous_client, fake_google, clean_database) -> None:
    response = sign_in_with(anonymous_client, fake_google, iat=int(time.time()) + 3600)
    assert failed(response, "google_failed")
    assert users(clean_database) == []
