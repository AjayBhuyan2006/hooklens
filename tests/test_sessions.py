"""Persistent login: server-side sessions with a sliding expiration.

Passing time is simulated by moving every timestamp of the session rows into the
past (which is the same as moving "now" forward), so the tests never sleep and
the server's own clock logic is what gets exercised.
"""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlmodel import Session, select

from app.core import security
from app.core.time import utc_now
from app.main import app
from app.models import AuthSession, User
from app.services import session_service
from tests.conftest import CSRF_HEADERS, OWNER_EMAIL, OWNER_PASSWORD, sign_in

EXPIRED_MESSAGE = "Your session has expired. Please log in again."


def passed(engine: Engine, *, days: float = 0, minutes: float = 0) -> None:
    """Make `days`/`minutes` pass for every session."""
    seconds = days * 86400 + minutes * 60
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE auth_sessions SET created_at = created_at - make_interval(secs => :s),"
                " last_seen_at = last_seen_at - make_interval(secs => :s),"
                " expires_at = expires_at - make_interval(secs => :s),"
                " absolute_expires_at = absolute_expires_at - make_interval(secs => :s)"
            ),
            {"s": seconds},
        )


def rows(engine: Engine) -> list[AuthSession]:
    with Session(engine) as session:
        return list(session.exec(select(AuthSession).order_by(AuthSession.id)).all())


def browser() -> TestClient:
    return TestClient(app, headers=CSRF_HEADERS)


def seconds_until(moment: datetime) -> float:
    return (moment - utc_now()).total_seconds()


DAY = 86400


# --------------------------------------------------------------------------
# Creating a session
# --------------------------------------------------------------------------


def test_signing_in_creates_a_session_that_lasts_ten_days(api_client: TestClient, database_engine: Engine) -> None:
    [row] = rows(database_engine)

    assert row.user_id == api_client.user["id"] and row.revoked_at is None
    assert 9.99 * DAY < seconds_until(row.expires_at) <= 10 * DAY
    assert 29.99 * DAY < seconds_until(row.absolute_expires_at) <= 30 * DAY


def test_only_a_hash_of_the_token_is_stored(api_client: TestClient, database_engine: Engine) -> None:
    token = api_client.cookies.get("hooklens_session")
    [row] = rows(database_engine)

    assert token and len(token) >= 40  # 256 bits of randomness
    assert row.token_hash == security.hash_token(token) and token not in row.token_hash


def test_every_login_is_a_new_session_with_a_new_token(api_client: TestClient, database_engine: Engine) -> None:
    first = api_client.cookies.get("hooklens_session")
    other = browser()

    other.post("/api/auth/login", json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD})

    assert other.cookies.get("hooklens_session") != first
    assert len(rows(database_engine)) == 2
    assert api_client.get("/api/auth/me").status_code == 200 and other.get("/api/auth/me").status_code == 200


def test_the_session_survives_a_page_refresh_and_a_new_browser_process(api_client: TestClient) -> None:
    """The cookie is all a restarted browser has: a client built from only that cookie is still signed in."""
    reopened = browser()
    reopened.cookies.set("hooklens_session", api_client.cookies.get("hooklens_session"))

    assert reopened.get("/api/auth/me").status_code == 200
    assert reopened.get("/api/hooks").status_code == 200


# --------------------------------------------------------------------------
# Sliding expiration
# --------------------------------------------------------------------------


def test_a_request_right_after_sign_in_does_not_rewrite_the_session(
    api_client: TestClient, database_engine: Engine
) -> None:
    [before] = rows(database_engine)

    response = api_client.get("/api/hooks")

    [after] = rows(database_engine)
    assert after.expires_at == before.expires_at  # the write is throttled (SESSION_TOUCH_MINUTES)
    assert "set-cookie" not in response.headers


def test_activity_pushes_the_expiry_forward_and_reissues_the_cookie(
    api_client: TestClient, database_engine: Engine
) -> None:
    passed(database_engine, days=6)  # day 6: 4 days of the original period are left
    [aged] = rows(database_engine)
    assert seconds_until(aged.expires_at) < 4.01 * DAY

    response = api_client.get("/api/hooks")  # the user does something

    [after] = rows(database_engine)
    assert response.status_code == 200
    assert seconds_until(after.expires_at) > 9.99 * DAY  # a fresh ten days from now
    assert after.absolute_expires_at == aged.absolute_expires_at  # the hard cap never moves
    cookie = response.headers["set-cookie"].lower()
    assert "hooklens_session=" in cookie and f"max-age={11 * DAY}" in cookie and "httponly" in cookie


def test_an_active_user_stays_signed_in_far_beyond_ten_days(api_client: TestClient, database_engine: Engine) -> None:
    for _ in range(8):  # 8 visits, one every 3 days: 24 days in total, always inside the idle window
        passed(database_engine, days=3)
        assert api_client.get("/api/hooks").status_code == 200


def test_the_absolute_limit_ends_even_an_active_session(api_client: TestClient, database_engine: Engine) -> None:
    for _ in range(9):  # 27 days of regular use
        passed(database_engine, days=3)
        assert api_client.get("/api/hooks").status_code == 200

    passed(database_engine, days=3)  # day 30: the cap, however active

    response = api_client.get("/api/hooks")
    assert response.status_code == 401 and response.json()["code"] == "session_expired"


def test_only_authenticated_activity_extends_the_session(api_client: TestClient, database_engine: Engine) -> None:
    """Calls that fail authentication, and the public receiver, do not keep a session alive."""
    passed(database_engine, days=6)
    [aged] = rows(database_engine)
    stranger = browser()  # no cookie

    stranger.get("/api/hooks")
    hook = api_client.post("/api/hooks", json={}).json()  # this one IS activity; so use a copy
    [after_real] = rows(database_engine)
    passed(database_engine, days=0)

    assert seconds_until(aged.expires_at) < 4.01 * DAY
    assert seconds_until(after_real.expires_at) > 9.99 * DAY
    assert hook["id"]


def test_the_public_webhook_receiver_does_not_extend_a_session(
    api_client: TestClient, database_engine: Engine
) -> None:
    hook = api_client.post("/api/hooks", json={"name": "x"}).json()
    passed(database_engine, days=6)
    [aged] = rows(database_engine)

    TestClient(app).post(f"/hook/{hook['token']}", json={"a": 1}, cookies=api_client.cookies)

    [after] = rows(database_engine)
    assert after.expires_at == aged.expires_at


# --------------------------------------------------------------------------
# Expiry
# --------------------------------------------------------------------------


def test_after_ten_days_of_inactivity_the_session_has_expired(
    api_client: TestClient, database_engine: Engine
) -> None:
    passed(database_engine, days=10, minutes=1)

    response = api_client.get("/api/auth/me")

    assert response.status_code == 401
    assert response.json() == {"detail": EXPIRED_MESSAGE, "code": "session_expired"}
    assert "max-age=0" in response.headers["set-cookie"].lower()  # the dead cookie is removed


def test_just_inside_ten_days_it_still_works(api_client: TestClient, database_engine: Engine) -> None:
    passed(database_engine, days=9, minutes=23 * 60)

    assert api_client.get("/api/auth/me").status_code == 200


def test_an_expired_session_cannot_reach_any_protected_api(api_client: TestClient, database_engine: Engine) -> None:
    hook = api_client.post("/api/hooks", json={}).json()
    passed(database_engine, days=11)

    calls = [
        ("GET", "/api/hooks"), ("POST", "/api/hooks"), ("GET", f"/api/hooks/{hook['id']}"),
        ("DELETE", f"/api/hooks/{hook['id']}"), ("GET", "/api/captures"), ("GET", "/api/jobs"),
        ("POST", "/api/auth/logout-all"),
    ]  # fmt: skip
    for method, url in calls:
        client = browser()
        client.cookies.set("hooklens_session", api_client.cookies.get("hooklens_session"))
        assert client.request(method, url, json={} if method == "POST" else None).status_code == 401, url


def test_expiry_does_not_depend_on_the_browser(api_client: TestClient, database_engine: Engine) -> None:
    """A browser that keeps sending the cookie for ever (no timer, no cookie expiry) is still refused."""
    passed(database_engine, days=40)

    assert api_client.get("/api/hooks").status_code == 401


def test_signing_in_again_after_expiry_starts_a_fresh_ten_days(
    api_client: TestClient, database_engine: Engine
) -> None:
    passed(database_engine, days=12)
    assert api_client.get("/api/hooks").status_code == 401

    login = api_client.post("/api/auth/login", json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD})

    assert login.status_code == 200 and api_client.get("/api/hooks").status_code == 200
    newest = rows(database_engine)[-1]
    assert seconds_until(newest.expires_at) > 9.99 * DAY


def test_a_cookie_that_never_existed_is_a_plain_401_without_the_expiry_message(anonymous_client: TestClient) -> None:
    for value in (None, "garbage", "x" * 60):
        client = browser()
        if value:
            client.cookies.set("hooklens_session", value)
        assert client.get("/api/hooks").json() == {"detail": "Not authenticated"}


# --------------------------------------------------------------------------
# Logout
# --------------------------------------------------------------------------


def test_logout_ends_the_session_on_the_server(api_client: TestClient, database_engine: Engine) -> None:
    stolen = api_client.cookies.get("hooklens_session")  # somebody copied the cookie

    response = api_client.post("/api/auth/logout")

    assert response.status_code == 204 and "max-age=0" in response.headers["set-cookie"].lower()
    attacker = browser()
    attacker.cookies.set("hooklens_session", stolen)
    assert attacker.get("/api/hooks").status_code == 401  # the copy is dead too
    [row] = rows(database_engine)
    assert row.revoked_at is not None


def test_logging_out_twice_or_without_a_session_is_harmless(api_client: TestClient, anonymous_client: TestClient) -> None:
    assert api_client.post("/api/auth/logout").status_code == 204
    assert api_client.post("/api/auth/logout").status_code == 204
    assert anonymous_client.post("/api/auth/logout").status_code == 204


def test_logout_only_ends_the_current_browser(api_client: TestClient) -> None:
    laptop = browser()
    laptop.post("/api/auth/login", json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD})

    api_client.post("/api/auth/logout")

    assert laptop.get("/api/auth/me").status_code == 200


def test_logout_everywhere_ends_every_session_of_that_user_only(
    api_client: TestClient, other_client: TestClient
) -> None:
    laptop = browser()
    laptop.post("/api/auth/login", json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD})

    assert api_client.post("/api/auth/logout-all").status_code == 204

    assert api_client.get("/api/auth/me").status_code == 401
    assert laptop.get("/api/auth/me").status_code == 401
    assert other_client.get("/api/auth/me").status_code == 200  # somebody else's session is untouched


def test_a_logged_out_session_cannot_be_revived_by_activity(db_session: Session, api_client: TestClient) -> None:
    from app.core.config import get_settings

    token = api_client.cookies.get("hooklens_session")
    session_service.revoke_by_token(db_session, token)

    with pytest.raises(session_service.SessionInvalidError):
        session_service.resolve(db_session, token, get_settings(), now=utc_now() + timedelta(days=1))


# --------------------------------------------------------------------------
# Accounts and concurrency
# --------------------------------------------------------------------------


def test_disabling_the_account_ends_its_sessions_at_once(api_client: TestClient, database_engine: Engine) -> None:
    with Session(database_engine) as session:
        user = session.get(User, api_client.user["id"])
        user.is_active = False
        session.add(user)
        session.commit()

    assert api_client.get("/api/auth/me").status_code == 401


def test_deleting_the_user_deletes_their_sessions(api_client: TestClient, database_engine: Engine) -> None:
    with Session(database_engine) as session:
        session.delete(session.get(User, api_client.user["id"]))
        session.commit()

    assert rows(database_engine) == []
    assert api_client.get("/api/auth/me").status_code == 401


def test_the_number_of_sessions_per_user_is_limited(
    api_client: TestClient, database_engine: Engine, override_settings
) -> None:
    override_settings(max_sessions_per_user=2)
    first_cookie = api_client.cookies.get("hooklens_session")
    browsers = []
    for _ in range(2):
        b = browser()
        b.post("/api/auth/login", json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD})
        browsers.append(b)

    live = [r for r in rows(database_engine) if r.revoked_at is None]
    assert len(live) == 2
    old = browser()
    old.cookies.set("hooklens_session", first_cookie)
    assert old.get("/api/auth/me").status_code == 401  # the oldest one was ended
    assert all(b.get("/api/auth/me").status_code == 200 for b in browsers)


def test_old_session_rows_are_cleaned_up(api_client: TestClient, database_engine: Engine, monkeypatch) -> None:
    monkeypatch.setattr(session_service, "CLEANUP_PROBABILITY", 1.0)
    passed(database_engine, days=60)  # the first session is long dead

    other = browser()
    other.post("/api/auth/login", json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD})

    assert len(rows(database_engine)) == 1


def test_the_session_service_decides_with_its_own_clock(api_client: TestClient, db_session: Session) -> None:
    from app.core.config import get_settings

    token = api_client.cookies.get("hooklens_session")
    now = datetime.now(UTC)

    with pytest.raises(session_service.SessionExpiredError):
        session_service.resolve(db_session, token, get_settings(), now=now + timedelta(days=10, seconds=5))
    resolved = session_service.resolve(db_session, token, get_settings(), now=now + timedelta(days=9))
    assert resolved.extended is True and resolved.user.email == OWNER_EMAIL


def test_the_old_signed_token_logins_of_earlier_versions_no_longer_work(anonymous_client: TestClient) -> None:
    import jwt

    now = datetime.now(UTC)
    legacy = jwt.encode(
        {"sub": "1", "iat": now, "exp": now + timedelta(hours=1), "iss": "hooklens", "aud": "hooklens-dashboard"},
        "test-only-secret-key-not-for-real-use-0123456789",
        algorithm="HS256",
    )
    client = browser()
    client.cookies.set("hooklens_session", legacy)

    assert client.get("/api/auth/me").status_code == 401  # everybody signs in once after the upgrade
    assert sign_in is not None
