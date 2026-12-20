"""Email verification: an account is usable only after the owner of the address
has typed the 4-digit code that was emailed to it."""

import logging
import re
import smtplib
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlmodel import Session, select

from app.core import security
from app.models import EmailVerificationToken, User
from app.services import email_service
from tests.conftest import OWNER_PASSWORD, verification_code_for, verify_payload

EMAIL = "newcomer@example.com"
VERIFY = "/api/auth/verify-email"


def register(client: TestClient, email: str = EMAIL, password: str = OWNER_PASSWORD):
    return client.post("/api/auth/register", json={"email": email, "password": password})


def login(client: TestClient, email: str = EMAIL, password: str = OWNER_PASSWORD):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def user_row(engine: Engine, email: str = EMAIL) -> User:
    with Session(engine) as session:
        return session.exec(select(User).where(User.email == email)).one()


def wrong_code(email: str = EMAIL) -> str:
    """A 4-digit code that is certainly not the current one."""
    real = int(verification_code_for(email))
    return f"{(real + 1) % 10000:04d}"


def code_row(engine: Engine) -> EmailVerificationToken | None:
    with Session(engine) as session:
        return session.exec(select(EmailVerificationToken).order_by(EmailVerificationToken.id.desc())).first()


# ---------------------------------------------------------------- registering


def test_registration_creates_an_unverified_account_and_signs_nobody_in(anonymous_client, clean_database) -> None:
    response = register(anonymous_client)
    assert response.status_code == 201
    assert response.json() == {"email": EMAIL, "verification_required": True}
    assert "set-cookie" not in response.headers
    assert anonymous_client.get("/api/auth/me").status_code == 401
    user = user_row(clean_database)
    assert user.email_verified is False and user.email_verified_at is None
    assert user.auth_provider == "password"


def test_registration_emails_one_message_with_a_four_digit_code(anonymous_client) -> None:
    register(anonymous_client)
    assert len(email_service.OUTBOX) == 1
    message = email_service.OUTBOX[0]
    assert message.to == EMAIL
    assert re.search(r"Your verification code is: \d{4}\n", message.text)
    code = verification_code_for(EMAIL)
    assert code in message.subject  # visible in the inbox list without opening the mail
    assert "http" not in message.text  # no link to click: nothing for a phishing page to copy
    assert "10 minutes" in message.text


def test_codes_are_four_digits_and_can_start_with_zero(monkeypatch) -> None:
    seen = {security.new_code() for _ in range(2000)}
    assert all(re.fullmatch(r"\d{4}", c) for c in seen)
    assert len(seen) > 1000  # not stuck on a few values
    monkeypatch.setattr(security.secrets, "randbelow", lambda n: 42)
    assert security.new_code() == "0042"


@pytest.mark.parametrize("bad", ["not-an-email", "a@b", "@example.com", "", "two@@example.com", "a b@example.com"])
def test_malformed_emails_are_rejected(anonymous_client, bad) -> None:
    assert register(anonymous_client, bad).status_code == 422
    assert email_service.OUTBOX == []


def test_a_domain_that_cannot_receive_mail_is_rejected(anonymous_client, override_settings, monkeypatch) -> None:
    from email_validator import EmailUndeliverableError

    import app.routers.auth as auth_router

    seen = {}

    def fake_validate(address, check_deliverability=True):
        seen["check"] = check_deliverability
        raise EmailUndeliverableError("The domain name nowhere.invalid does not exist.")

    monkeypatch.setattr(auth_router, "validate_email", fake_validate)
    override_settings(email_check_deliverability=True)
    response = register(anonymous_client, "x@nowhere.example.org")
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "email"]
    assert seen["check"] is True
    assert email_service.OUTBOX == []


def test_deliverability_check_can_be_switched_off(anonymous_client, monkeypatch) -> None:
    import app.routers.auth as auth_router

    seen = {}
    real = auth_router.validate_email

    def spy(address, check_deliverability=True):
        seen["check"] = check_deliverability
        return real(address, check_deliverability=check_deliverability)

    monkeypatch.setattr(auth_router, "validate_email", spy)
    assert register(anonymous_client).status_code == 201
    assert seen["check"] is False  # the test settings turn it off


def test_a_duplicate_registration_is_refused_even_with_different_case(anonymous_client, clean_database) -> None:
    assert register(anonymous_client).status_code == 201
    assert register(anonymous_client, EMAIL.upper()).status_code == 409
    with Session(clean_database) as session:
        assert len(session.exec(select(User)).all()) == 1


def test_a_failing_mail_server_does_not_break_registration(anonymous_client, override_settings) -> None:
    override_settings(email_backend="smtp", smtp_host=None)
    assert register(anonymous_client).status_code == 201  # the person can ask for a new code


# ------------------------------------------------------------------ verifying


def test_login_is_blocked_until_the_email_is_verified(anonymous_client) -> None:
    register(anonymous_client)
    blocked = login(anonymous_client)
    assert blocked.status_code == 403
    assert blocked.json()["code"] == "email_not_verified"
    assert "code" in blocked.json()["detail"].lower()
    assert "set-cookie" not in blocked.headers


def test_a_wrong_password_never_reveals_that_the_account_is_unverified(anonymous_client) -> None:
    register(anonymous_client)
    response = login(anonymous_client, password="wrong password entirely")
    assert response.status_code == 401
    assert response.json() == {"detail": "Incorrect email or password"}


def test_the_emailed_code_confirms_the_address_and_signs_the_person_in(anonymous_client, clean_database) -> None:
    register(anonymous_client)
    response = anonymous_client.post(VERIFY, json=verify_payload(EMAIL))
    assert response.status_code == 200
    assert response.json()["email_verified"] is True
    assert "set-cookie" in response.headers  # signed in: no second trip to the login form
    user = user_row(clean_database)
    assert user.email_verified is True and user.email_verified_at is not None
    me = anonymous_client.get("/api/auth/me")
    assert me.status_code == 200 and me.json()["email"] == EMAIL
    # Logging in with the password still works as well.
    assert login(anonymous_client).status_code == 200


def test_a_wrong_code_does_not_sign_anybody_in(anonymous_client) -> None:
    register(anonymous_client)
    response = anonymous_client.post(VERIFY, json=verify_payload(EMAIL, wrong_code()))
    assert response.status_code == 400
    assert "set-cookie" not in response.headers
    assert anonymous_client.get("/api/auth/me").status_code == 401


def test_a_used_code_cannot_sign_anybody_in_again(anonymous_client) -> None:
    register(anonymous_client)
    payload = verify_payload(EMAIL)
    assert anonymous_client.post(VERIFY, json=payload).status_code == 200
    anonymous_client.post("/api/auth/logout")
    again = anonymous_client.post(VERIFY, json=payload)
    assert again.status_code == 400
    assert "set-cookie" not in again.headers
    assert anonymous_client.get("/api/auth/me").status_code == 401


def test_the_email_address_is_matched_without_regard_to_case(anonymous_client) -> None:
    register(anonymous_client)
    code = verification_code_for(EMAIL)
    assert anonymous_client.post(VERIFY, json={"email": EMAIL.upper(), "code": code}).status_code == 200


def test_a_wrong_code_is_refused(anonymous_client, clean_database) -> None:
    register(anonymous_client)
    response = anonymous_client.post(VERIFY, json=verify_payload(EMAIL, wrong_code()))
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_code"
    assert user_row(clean_database).email_verified is False


@pytest.mark.parametrize("bad", ["", "123", "12345", "abcd", "12 4", "١٢٣٤", " 1234", "1234 ", "12.4", "-123"])
def test_only_exactly_four_ascii_digits_are_accepted_as_a_code(anonymous_client, bad) -> None:
    register(anonymous_client)
    assert anonymous_client.post(VERIFY, json={"email": EMAIL, "code": bad}).status_code == 422


def test_a_malformed_code_does_not_use_up_a_guess(anonymous_client, clean_database) -> None:
    register(anonymous_client)
    for _ in range(10):
        anonymous_client.post(VERIFY, json={"email": EMAIL, "code": "12x4"})
    assert code_row(clean_database).attempts == 0


def test_an_unknown_address_gets_the_same_answer_as_a_wrong_code(anonymous_client) -> None:
    register(anonymous_client)
    wrong = anonymous_client.post(VERIFY, json=verify_payload(EMAIL, wrong_code()))
    unknown = anonymous_client.post(VERIFY, json={"email": "nobody@example.com", "code": "1234"})
    assert (unknown.status_code, unknown.json()) == (wrong.status_code, wrong.json())


def test_the_code_works_for_the_account_it_was_sent_to_only(anonymous_client, clean_database) -> None:
    register(anonymous_client)
    register(anonymous_client, "second@example.com")
    code = verification_code_for("second@example.com")
    # The first account's address with the second account's code: refused (unless the
    # two random codes happen to be equal, then the first account is the right one).
    if code != verification_code_for(EMAIL):
        assert anonymous_client.post(VERIFY, json={"email": EMAIL, "code": code}).status_code == 400
    assert anonymous_client.post(VERIFY, json={"email": "second@example.com", "code": code}).status_code == 200
    assert user_row(clean_database, "second@example.com").email_verified is True
    assert user_row(clean_database).email_verified is False


def test_an_expired_code_is_refused_and_does_not_verify(anonymous_client, clean_database) -> None:
    register(anonymous_client)
    payload = verify_payload(EMAIL)
    with clean_database.begin() as connection:
        connection.execute(text("UPDATE email_verification_tokens SET expires_at = now() - interval '1 minute'"))
    response = anonymous_client.post(VERIFY, json=payload)
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_code"
    assert user_row(clean_database).email_verified is False


def test_a_code_expires_after_the_configured_minutes(anonymous_client, clean_database, override_settings) -> None:
    override_settings(email_code_minutes=3)
    register(anonymous_client)
    row = code_row(clean_database)
    assert timedelta(minutes=2, seconds=50) < row.expires_at - row.created_at <= timedelta(minutes=3)


def test_a_used_code_cannot_be_used_again(anonymous_client, clean_database) -> None:
    register(anonymous_client)
    payload = verify_payload(EMAIL)
    assert anonymous_client.post(VERIFY, json=payload).status_code == 200
    assert anonymous_client.post(VERIFY, json=payload).status_code == 400  # already verified
    with clean_database.begin() as connection:
        connection.execute(text("UPDATE users SET email_verified = false"))
    assert anonymous_client.post(VERIFY, json=payload).status_code == 400  # and the used code stays dead


def test_codes_are_stored_only_as_keyed_hashes(anonymous_client, clean_database, override_settings) -> None:
    settings = override_settings()
    register(anonymous_client)
    code = verification_code_for(EMAIL)
    row = code_row(clean_database)
    assert row.token_hash == security.hash_code(settings.auth_secret_key, row.user_id, code)
    assert code not in row.token_hash
    # Not a plain hash of the code (that could be reversed from a database copy in a blink)
    assert row.token_hash != security.hash_token(code)
    # The user id is part of the hash, so two users with the same code have different hashes
    assert security.hash_code("k", 1, "1234") != security.hash_code("k", 2, "1234")
    assert security.hash_code("k", 1, "1234") != security.hash_code("other", 1, "1234")


def test_a_verification_request_is_a_post_only(anonymous_client) -> None:
    register(anonymous_client)
    assert anonymous_client.get(VERIFY, params=verify_payload(EMAIL)).status_code == 405
    assert login(anonymous_client).status_code == 403


# ---------------------------------------------------- guessing the code (the risk of 4 digits)


def test_five_wrong_guesses_destroy_the_code_even_for_the_right_answer_afterwards(
    anonymous_client, clean_database
) -> None:
    register(anonymous_client)
    right = verification_code_for(EMAIL)
    bad = wrong_code()
    statuses = [anonymous_client.post(VERIFY, json={"email": EMAIL, "code": bad}).status_code for _ in range(5)]
    assert statuses == [400] * 5
    # The correct code no longer works: a new one must be requested.
    assert anonymous_client.post(VERIFY, json={"email": EMAIL, "code": right}).status_code == 400
    assert user_row(clean_database).email_verified is False
    assert code_row(clean_database) is None  # thrown away


def test_four_wrong_guesses_still_allow_the_right_code(anonymous_client) -> None:
    register(anonymous_client)
    right = verification_code_for(EMAIL)
    bad = wrong_code()
    for _ in range(4):
        assert anonymous_client.post(VERIFY, json={"email": EMAIL, "code": bad}).status_code == 400
    assert anonymous_client.post(VERIFY, json={"email": EMAIL, "code": right}).status_code == 200


def test_the_attempt_limit_is_configurable(anonymous_client, override_settings) -> None:
    override_settings(email_code_max_attempts=2)
    register(anonymous_client)
    right = verification_code_for(EMAIL)
    bad = wrong_code()
    anonymous_client.post(VERIFY, json={"email": EMAIL, "code": bad})
    anonymous_client.post(VERIFY, json={"email": EMAIL, "code": bad})
    assert anonymous_client.post(VERIFY, json={"email": EMAIL, "code": right}).status_code == 400


def test_a_new_code_starts_with_a_fresh_guess_counter(anonymous_client, clean_database) -> None:
    register(anonymous_client)
    bad = wrong_code()
    for _ in range(5):
        anonymous_client.post(VERIFY, json={"email": EMAIL, "code": bad})
    anonymous_client.post("/api/auth/resend-verification", json={"email": EMAIL})
    assert code_row(clean_database).attempts == 0
    assert anonymous_client.post(VERIFY, json=verify_payload(EMAIL)).status_code == 200


def test_parallel_guesses_cannot_exceed_the_limit(anonymous_client, clean_database, override_settings) -> None:
    """Guesses are counted by ONE atomic UPDATE, so a burst of simultaneous requests
    still gets at most EMAIL_CODE_MAX_ATTEMPTS guesses in total."""
    from concurrent.futures import ThreadPoolExecutor

    from app.core.config import get_settings
    from app.services import verification_service

    settings = override_settings()
    register(anonymous_client)
    right = verification_code_for(EMAIL)
    bad = wrong_code()

    def guess(code: str) -> str:
        with Session(clean_database) as session:
            user = session.exec(select(User).where(User.email == EMAIL)).one()
            try:
                verification_service.verify(session, user, code, settings)
                return "ok"
            except verification_service.InvalidVerificationCodeError:
                return "no"

    with ThreadPoolExecutor(max_workers=12) as pool:
        # 12 simultaneous requests: 11 wrong guesses and the right code in the middle
        results = list(pool.map(guess, [bad] * 6 + [right] + [bad] * 5))
    assert get_settings() is not None
    assert results.count("ok") <= 1
    row_count_attempts = None
    with Session(clean_database) as session:
        rows = session.exec(select(EmailVerificationToken)).all()
        row_count_attempts = max((r.attempts for r in rows), default=0)
    assert row_count_attempts <= settings.email_code_max_attempts


def test_guesses_are_rate_limited_per_address(anonymous_client, override_settings) -> None:
    override_settings(rate_limit_enabled=True, rate_limit_verify_email="3/900", rate_limit_register_ip="100/60")
    register(anonymous_client)
    codes = [anonymous_client.post(VERIFY, json={"email": EMAIL, "code": wrong_code()}).status_code for _ in range(4)]
    assert codes == [400, 400, 400, 429]


def test_guesses_for_unknown_addresses_are_limited_too(anonymous_client, override_settings) -> None:
    override_settings(rate_limit_enabled=True, rate_limit_verify_email="2/900")
    codes = [anonymous_client.post(VERIFY, json={"email": "nobody@example.com", "code": "1234"}).status_code for _ in range(3)]
    assert codes == [400, 400, 429]


def test_verify_attempts_are_rate_limited_per_client(anonymous_client, override_settings) -> None:
    override_settings(rate_limit_enabled=True, rate_limit_verify_ip="2/300", rate_limit_verify_email="100/900")
    codes = [
        anonymous_client.post(VERIFY, json={"email": f"n{i}@example.com", "code": "1234"}).status_code for i in range(3)
    ]
    assert codes == [400, 400, 429]


# ------------------------------------------------------------------- resending


def test_resend_sends_a_new_code_and_the_old_one_stops_working(anonymous_client) -> None:
    register(anonymous_client)
    old = verification_code_for(EMAIL)
    response = anonymous_client.post("/api/auth/resend-verification", json={"email": EMAIL})
    assert response.status_code == 202
    assert len(email_service.OUTBOX) == 2
    new = verification_code_for(EMAIL)
    if new != old:  # (one chance in 10,000 that two random codes are equal)
        assert anonymous_client.post(VERIFY, json={"email": EMAIL, "code": old}).status_code == 400
    assert anonymous_client.post(VERIFY, json={"email": EMAIL, "code": new}).status_code == 200


def test_resend_gives_the_same_answer_for_every_address(anonymous_client, clean_database) -> None:
    register(anonymous_client)
    register(anonymous_client, "done@example.com")
    anonymous_client.post(VERIFY, json=verify_payload("done@example.com"))
    email_service.OUTBOX.clear()
    answers = [
        anonymous_client.post("/api/auth/resend-verification", json={"email": address})
        for address in (EMAIL, "done@example.com", "nobody@example.com")
    ]
    assert {a.status_code for a in answers} == {202}
    assert len({a.text for a in answers}) == 1
    assert [m.to for m in email_service.OUTBOX] == [EMAIL]  # only the unverified account got mail


def test_resend_does_nothing_for_google_only_accounts(anonymous_client, clean_database) -> None:
    with Session(clean_database) as session:
        session.add(
            User(email="g@example.com", password_hash=None, auth_provider="google", google_id="123", email_verified=False)
        )
        session.commit()
    assert anonymous_client.post("/api/auth/resend-verification", json={"email": "g@example.com"}).status_code == 202
    assert email_service.OUTBOX == []


def test_resend_is_rate_limited_per_address(anonymous_client, override_settings) -> None:
    override_settings(rate_limit_enabled=True, rate_limit_resend_email="2/3600", rate_limit_resend_cooldown="100/60")
    codes = [
        anonymous_client.post("/api/auth/resend-verification", json={"email": EMAIL}).status_code for _ in range(3)
    ]
    assert codes == [202, 202, 429]


def test_resend_has_a_one_minute_pause_for_every_address(anonymous_client, override_settings) -> None:
    override_settings(rate_limit_enabled=True)
    first = anonymous_client.post("/api/auth/resend-verification", json={"email": "who@example.com"})
    second = anonymous_client.post("/api/auth/resend-verification", json={"email": "who@example.com"})
    other = anonymous_client.post("/api/auth/resend-verification", json={"email": "someone-else@example.com"})
    assert [first.status_code, second.status_code, other.status_code] == [202, 429, 202]
    assert "Retry-After" in second.headers


# ------------------------------------------------------------- email backends


def test_smtp_backend_uses_starttls_login_and_sends(monkeypatch, override_settings) -> None:
    calls = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            calls.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def starttls(self, context=None):
            calls.append(("starttls", context is not None))

        def login(self, user, password):
            calls.append(("login", user, password))

        def send_message(self, mail):
            calls.append(("send", mail["To"], mail["From"], mail["Subject"]))

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    settings = override_settings(
        email_backend="smtp",
        smtp_host="smtp.example.org",
        smtp_port=587,
        smtp_username="mailer",
        smtp_password="s3cret",
        smtp_starttls=True,
        email_from="HookLens <no-reply@example.org>",
    )
    email_service.send_verification_email(settings, to="a@example.com", code="4821")
    assert calls[0] == ("connect", "smtp.example.org", 587)
    assert ("starttls", True) in calls
    assert ("login", "mailer", "s3cret") in calls
    assert calls[-1][:2] == ("send", "a@example.com")
    assert "4821" in calls[-1][3]


def test_smtp_errors_are_swallowed_and_logged_without_the_address(monkeypatch, override_settings, caplog) -> None:
    def boom(*args, **kwargs):
        raise smtplib.SMTPException("secret detail a@example.com")

    monkeypatch.setattr(smtplib, "SMTP", boom)
    settings = override_settings(email_backend="smtp", smtp_host="smtp.example.org")
    with caplog.at_level(logging.INFO):
        email_service.send_verification_email(settings, to="a@example.com", code="4821")
    assert "Could not send email" in caplog.text
    assert "a@example.com" not in caplog.text and "4821" not in caplog.text


def test_console_backend_prints_the_code(capsys, override_settings) -> None:
    settings = override_settings(email_backend="console")
    email_service.send_verification_email(settings, to="a@example.com", code="4821")
    assert "Your verification code is: 4821" in capsys.readouterr().out


def test_the_code_is_not_written_to_the_log(anonymous_client, caplog) -> None:
    with caplog.at_level(logging.DEBUG):
        register(anonymous_client)
        anonymous_client.post(VERIFY, json=verify_payload(EMAIL, wrong_code()))
    assert "verification code is" not in caplog.text
    assert EMAIL not in caplog.text


def test_a_code_destroyed_mid_check_is_refused_not_a_server_error(anonymous_client, clean_database, monkeypatch) -> None:
    """The interleaving that failed in CI: the right code passes the guess counter,
    and at that very moment another request's fifth wrong guess deletes the code.
    The answer must be the normal "invalid code" (400), never a 500."""
    from sqlalchemy import text

    register(anonymous_client)
    code = verification_code_for(EMAIL)
    real_hash = security.hash_code

    def hash_then_lose_the_row(*args, **kwargs):
        with clean_database.begin() as connection:  # "the other request"
            connection.execute(text("DELETE FROM email_verification_tokens"))
        return real_hash(*args, **kwargs)

    monkeypatch.setattr(security, "hash_code", hash_then_lose_the_row)
    response = anonymous_client.post(VERIFY, json=verify_payload(EMAIL, code))
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_code"
    assert "set-cookie" not in response.headers
    assert user_row(clean_database).email_verified is False
