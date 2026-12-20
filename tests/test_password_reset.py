"""Forgot password: a 6-digit code is emailed; with it the person chooses a new
password, every old login ends, and they are signed in."""

import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlmodel import Session, select

from app.core import security
from app.core.config import get_settings
from app.core.time import utc_now
from app.models import AuthSession, PasswordResetCode, User
from app.services import email_service
from tests.conftest import CSRF_HEADERS, OWNER_PASSWORD, sign_in

EMAIL = "forgetful@example.com"
NEW_PASSWORD = "a brand new passphrase"
FORGOT = "/api/auth/forgot-password"
RESET = "/api/auth/reset-password"


def reset_code_for(email: str) -> str:
    """The 6-digit code in the newest reset email sent to `email` (test mailbox)."""
    for message in reversed(email_service.OUTBOX):
        if message.to == email.strip().lower() and "reset code is" in message.text:
            found = re.search(r"reset code is: (\d{6})", message.text)
            assert found, message.text
            return found.group(1)
    raise AssertionError(f"no reset email for {email}")


def wrong_code(email: str = EMAIL) -> str:
    return f"{(int(reset_code_for(email)) + 1) % 1_000_000:06d}"


def body(code: str | None = None, email: str = EMAIL, password: str = NEW_PASSWORD) -> dict:
    return {"email": email, "code": code or reset_code_for(email), "new_password": password}


def make_account(client: TestClient, email: str = EMAIL) -> None:
    """A verified password account (the client ends up signed in; tests that need
    an anonymous visitor use a second client)."""
    sign_in(client, email)


@pytest.fixture
def account(anonymous_client: TestClient) -> TestClient:
    make_account(anonymous_client)
    anonymous_client.post("/api/auth/logout")
    email_service.OUTBOX.clear()
    return anonymous_client


def row(engine: Engine) -> PasswordResetCode | None:
    with Session(engine) as session:
        return session.exec(select(PasswordResetCode).order_by(PasswordResetCode.id.desc())).first()


# --------------------------------------------------------------- asking for a code


def test_a_code_with_six_digits_is_emailed(account) -> None:
    assert account.post(FORGOT, json={"email": EMAIL}).status_code == 202
    [message] = email_service.OUTBOX
    assert message.to == EMAIL
    assert re.fullmatch(r"\d{6}", reset_code_for(EMAIL))
    assert "password reset code is" in message.text.lower()
    assert reset_code_for(EMAIL) in message.subject
    assert "http" not in message.text  # a code, never a link


def test_the_answer_is_the_same_for_every_address(account, clean_database) -> None:
    with Session(clean_database) as session:
        session.add(
            User(email="g@example.com", password_hash=None, auth_provider="google", google_id="1", email_verified=True)
        )
        session.commit()
    answers = [account.post(FORGOT, json={"email": a}) for a in (EMAIL, "nobody@example.com", "g@example.com")]
    assert {a.status_code for a in answers} == {202}
    assert len({a.text for a in answers}) == 1
    assert [m.to for m in email_service.OUTBOX] == [EMAIL]  # only the password account got mail


def test_a_disabled_account_gets_no_code(account, clean_database) -> None:
    with Session(clean_database) as session:
        user = session.exec(select(User).where(User.email == EMAIL)).one()
        user.is_active = False
        session.add(user)
        session.commit()
    assert account.post(FORGOT, json={"email": EMAIL}).status_code == 202
    assert email_service.OUTBOX == []


def test_the_address_is_matched_without_regard_to_case(account) -> None:
    account.post(FORGOT, json={"email": EMAIL.upper()})
    assert [m.to for m in email_service.OUTBOX] == [EMAIL]


def test_a_new_code_replaces_the_old_one(account) -> None:
    account.post(FORGOT, json={"email": EMAIL})
    first = reset_code_for(EMAIL)
    account.post(FORGOT, json={"email": EMAIL})
    second = reset_code_for(EMAIL)
    if first != second:  # (one in a million they are equal)
        assert account.post(RESET, json=body(first)).status_code == 400


def test_malformed_email_is_refused(account) -> None:
    assert account.post(FORGOT, json={"email": "not an email"}).status_code == 422


# ------------------------------------------------------------ choosing a new password


def test_the_code_sets_the_new_password_and_signs_the_person_in(account, clean_database) -> None:
    account.post(FORGOT, json={"email": EMAIL})
    response = account.post(RESET, json=body())
    assert response.status_code == 200
    assert response.json()["email"] == EMAIL
    assert "set-cookie" in response.headers
    assert account.get("/api/auth/me").status_code == 200  # on the dashboard without logging in
    other = TestClient(account.app, headers=CSRF_HEADERS)
    assert other.post("/api/auth/login", json={"email": EMAIL, "password": NEW_PASSWORD}).status_code == 200
    assert other.post("/api/auth/login", json={"email": EMAIL, "password": OWNER_PASSWORD}).status_code == 401


def test_a_reset_ends_every_other_login(account, clean_database) -> None:
    stolen = TestClient(account.app, headers=CSRF_HEADERS)
    assert stolen.post("/api/auth/login", json={"email": EMAIL, "password": OWNER_PASSWORD}).status_code == 200
    assert stolen.get("/api/auth/me").status_code == 200
    account.post(FORGOT, json={"email": EMAIL})
    assert account.post(RESET, json=body()).status_code == 200
    assert stolen.get("/api/auth/me").status_code == 401  # the old session is dead
    with Session(clean_database) as session:
        live = session.exec(select(AuthSession).where(AuthSession.revoked_at.is_(None))).all()
    assert len(live) == 1  # only the new one


def test_a_code_works_once(account) -> None:
    account.post(FORGOT, json={"email": EMAIL})
    payload = body()
    assert account.post(RESET, json=payload).status_code == 200
    account.post("/api/auth/logout")
    again = account.post(RESET, json={**payload, "new_password": "another passphrase here"})
    assert again.status_code == 400
    assert "set-cookie" not in again.headers
    assert account.get("/api/auth/me").status_code == 401


def test_a_wrong_code_changes_nothing_and_signs_nobody_in(account) -> None:
    account.post(FORGOT, json={"email": EMAIL})
    response = account.post(RESET, json=body(wrong_code()))
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_code"
    assert "set-cookie" not in response.headers
    assert account.get("/api/auth/me").status_code == 401
    assert account.post("/api/auth/login", json={"email": EMAIL, "password": OWNER_PASSWORD}).status_code == 200


def test_an_unknown_address_gets_the_same_answer_as_a_wrong_code(account) -> None:
    account.post(FORGOT, json={"email": EMAIL})
    wrong = account.post(RESET, json=body(wrong_code()))
    unknown = account.post(RESET, json=body("123456", "nobody@example.com"))
    assert (wrong.status_code, wrong.json()) == (unknown.status_code, unknown.json())


def test_the_code_works_for_its_own_account_only(account) -> None:
    other = TestClient(account.app, headers=CSRF_HEADERS)
    make_account(other, "second@example.com")
    other.post("/api/auth/logout")
    account.post(FORGOT, json={"email": EMAIL})
    code = reset_code_for(EMAIL)
    assert account.post(RESET, json=body(code, "second@example.com")).status_code == 400


def test_an_expired_code_is_refused(account, clean_database) -> None:
    account.post(FORGOT, json={"email": EMAIL})
    with Session(clean_database) as session:
        found = session.exec(select(PasswordResetCode)).one()
        found.expires_at = utc_now() - timedelta(seconds=1)
        session.add(found)
        session.commit()
    assert account.post(RESET, json=body()).status_code == 400


def test_a_code_lasts_the_configured_minutes(account, clean_database, override_settings) -> None:
    override_settings(password_reset_minutes=3)
    account.post(FORGOT, json={"email": EMAIL})
    found = row(clean_database)
    lifetime = (found.expires_at - found.created_at).total_seconds()
    assert 179 <= lifetime <= 181


@pytest.mark.parametrize("bad", ["123", "1234", "12345", "1234567", "12345a", "１２３４５６", " 12345", ""])
def test_only_exactly_six_ascii_digits_are_accepted(account, bad) -> None:
    account.post(FORGOT, json={"email": EMAIL})
    assert account.post(RESET, json=body(bad if bad else "x")).status_code == 422


def test_a_malformed_code_does_not_use_up_a_guess(account, clean_database) -> None:
    account.post(FORGOT, json={"email": EMAIL})
    for _ in range(10):
        account.post(RESET, json=body("12ab"))
    assert row(clean_database).attempts == 0


@pytest.mark.parametrize("password", ["short", "         ", EMAIL])
def test_a_weak_new_password_is_refused_before_the_code_is_checked(account, clean_database, password) -> None:
    account.post(FORGOT, json={"email": EMAIL})
    assert account.post(RESET, json=body(password=password)).status_code == 422
    assert row(clean_database).attempts == 0


def test_the_new_password_is_stored_as_an_argon2_hash(account, clean_database) -> None:
    account.post(FORGOT, json={"email": EMAIL})
    account.post(RESET, json=body())
    with Session(clean_database) as session:
        stored = session.exec(select(User).where(User.email == EMAIL)).one().password_hash
    assert stored.startswith("$argon2") and NEW_PASSWORD not in stored


def test_resetting_confirms_an_unverified_address(anonymous_client, clean_database) -> None:
    anonymous_client.post("/api/auth/register", json={"email": EMAIL, "password": OWNER_PASSWORD})
    email_service.OUTBOX.clear()
    anonymous_client.post(FORGOT, json={"email": EMAIL})
    assert anonymous_client.post(RESET, json=body()).status_code == 200
    with Session(clean_database) as session:
        user = session.exec(select(User).where(User.email == EMAIL)).one()
    assert user.email_verified is True and user.email_verified_at is not None


# ------------------------------------------------------------------ guessing limits


def test_five_wrong_guesses_destroy_the_code_even_for_the_right_answer_afterwards(account, clean_database) -> None:
    account.post(FORGOT, json={"email": EMAIL})
    right, bad = reset_code_for(EMAIL), wrong_code()
    for _ in range(5):
        assert account.post(RESET, json=body(bad)).status_code == 400
    assert row(clean_database) is None
    assert account.post(RESET, json=body(right)).status_code == 400


def test_four_wrong_guesses_still_allow_the_right_code(account) -> None:
    account.post(FORGOT, json={"email": EMAIL})
    right, bad = reset_code_for(EMAIL), wrong_code()
    for _ in range(4):
        assert account.post(RESET, json=body(bad)).status_code == 400
    assert account.post(RESET, json=body(right)).status_code == 200


def test_parallel_guesses_cannot_exceed_the_limit(account, clean_database) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from app.services import password_reset_service

    settings = get_settings()
    account.post(FORGOT, json={"email": EMAIL})
    right, bad = reset_code_for(EMAIL), wrong_code()

    def guess(code: str) -> str:
        with Session(clean_database) as session:
            user = session.exec(select(User).where(User.email == EMAIL)).one()
            try:
                password_reset_service.reset(session, user, code, NEW_PASSWORD, settings)
                return "ok"
            except password_reset_service.InvalidResetCodeError:
                return "no"

    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(guess, [bad] * 6 + [right] + [bad] * 5))
    assert results.count("ok") <= 1
    with Session(clean_database) as session:
        left = session.exec(select(PasswordResetCode)).all()
    assert all(r.attempts <= settings.password_reset_max_attempts for r in left)


def test_a_sign_up_code_is_not_a_reset_code(anonymous_client, clean_database) -> None:
    """The two kinds of code live in different tables and hash differently."""
    secret = get_settings().auth_secret_key
    assert security.hash_code(secret, 1, "123456") != security.hash_reset_code(secret, 1, "123456")


# ----------------------------------------------------------------------- rate limits


def test_asking_for_codes_is_limited_per_address(account, override_settings) -> None:
    override_settings(rate_limit_enabled=True, rate_limit_forgot_email="2/3600", rate_limit_forgot_cooldown="100/60")
    codes = [account.post(FORGOT, json={"email": EMAIL}).status_code for _ in range(3)]
    assert codes == [202, 202, 429]


def test_asking_for_codes_is_limited_for_unknown_addresses_too(anonymous_client, override_settings) -> None:
    override_settings(rate_limit_enabled=True, rate_limit_forgot_email="2/3600", rate_limit_forgot_cooldown="100/60")
    codes = [anonymous_client.post(FORGOT, json={"email": "nobody@example.com"}).status_code for _ in range(3)]
    assert codes == [202, 202, 429]


def test_there_is_a_one_minute_pause_between_codes(account, override_settings) -> None:
    override_settings(rate_limit_enabled=True)
    assert account.post(FORGOT, json={"email": EMAIL}).status_code == 202
    second = account.post(FORGOT, json={"email": EMAIL})
    assert second.status_code == 429 and "retry-after" in second.headers


def test_requests_are_limited_per_client(anonymous_client, override_settings) -> None:
    override_settings(rate_limit_enabled=True, rate_limit_forgot_ip="2/3600", rate_limit_forgot_cooldown="100/60",
                      rate_limit_forgot_email="100/3600")
    codes = [anonymous_client.post(FORGOT, json={"email": f"x{i}@example.com"}).status_code for i in range(3)]
    assert codes == [202, 202, 429]


def test_reset_guesses_are_limited_per_address_even_for_unknown_ones(anonymous_client, override_settings) -> None:
    override_settings(rate_limit_enabled=True, rate_limit_reset_email="2/900", rate_limit_reset_ip="100/300")
    codes = [anonymous_client.post(RESET, json=body("123456", "nobody@example.com")).status_code for _ in range(3)]
    assert codes == [400, 400, 429]


# -------------------------------------------------------------------------- storage


def test_the_code_is_stored_only_as_a_keyed_hash(account, clean_database) -> None:
    account.post(FORGOT, json={"email": EMAIL})
    code = reset_code_for(EMAIL)
    found = row(clean_database)
    assert code not in found.code_hash and len(found.code_hash) == 64
    assert found.code_hash == security.hash_reset_code(get_settings().auth_secret_key, found.user_id, code)


def test_deleting_a_user_deletes_their_codes(account, clean_database) -> None:
    account.post(FORGOT, json={"email": EMAIL})
    with Session(clean_database) as session:
        session.exec(select(User))  # warm up
    with clean_database.begin() as connection:
        from sqlalchemy import text

        connection.execute(text("DELETE FROM auth_sessions"))
        connection.execute(text("DELETE FROM users WHERE email = :e"), {"e": EMAIL})
    assert row(clean_database) is None


def test_the_code_is_not_written_to_the_log(account, caplog) -> None:
    import logging

    with caplog.at_level(logging.DEBUG):
        account.post(FORGOT, json={"email": EMAIL})
        code = reset_code_for(EMAIL)
        account.post(RESET, json=body(wrong_code()))
    assert code not in caplog.text and EMAIL not in caplog.text


def test_a_code_destroyed_mid_check_is_refused_not_a_server_error(account, clean_database, monkeypatch) -> None:
    """Same interleaving as for sign-up codes: the right code passes the guess
    counter while another request's last wrong guess deletes it."""
    from sqlalchemy import text

    account.post(FORGOT, json={"email": EMAIL})
    payload = body()
    real_hash = security.hash_reset_code

    def hash_then_lose_the_row(*args, **kwargs):
        with clean_database.begin() as connection:
            connection.execute(text("DELETE FROM password_reset_codes"))
        return real_hash(*args, **kwargs)

    monkeypatch.setattr(security, "hash_reset_code", hash_then_lose_the_row)
    response = account.post(RESET, json=payload)
    assert response.status_code == 400
    assert "set-cookie" not in response.headers
    monkeypatch.undo()
    assert account.post("/api/auth/login", json={"email": EMAIL, "password": OWNER_PASSWORD}).status_code == 200


def test_two_right_codes_at_once_reset_the_password_only_once(account, clean_database) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from app.services import password_reset_service

    settings = get_settings()
    account.post(FORGOT, json={"email": EMAIL})
    right = reset_code_for(EMAIL)

    def attempt(password: str) -> str:
        with Session(clean_database) as session:
            user = session.exec(select(User).where(User.email == EMAIL)).one()
            try:
                password_reset_service.reset(session, user, right, password, settings)
                return "ok"
            except password_reset_service.InvalidResetCodeError:
                return "no"

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(attempt, [f"password number {i} here" for i in range(8)]))
    assert results.count("ok") == 1
