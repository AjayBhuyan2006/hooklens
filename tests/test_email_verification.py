"""Email verification: an account is usable only after the owner of the address
has opened the link that was emailed to it."""

import logging
import smtplib
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlmodel import Session, select

from app.core import security
from app.models import EmailVerificationToken, User
from app.services import email_service
from tests.conftest import OWNER_PASSWORD, verification_token_for

EMAIL = "newcomer@example.com"


def register(client: TestClient, email: str = EMAIL, password: str = OWNER_PASSWORD):
    return client.post("/api/auth/register", json={"email": email, "password": password})


def login(client: TestClient, email: str = EMAIL, password: str = OWNER_PASSWORD):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def user_row(engine: Engine, email: str = EMAIL) -> User:
    with Session(engine) as session:
        return session.exec(select(User).where(User.email == email)).one()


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


def test_registration_emails_one_link_to_the_address(anonymous_client) -> None:
    register(anonymous_client)
    assert len(email_service.OUTBOX) == 1
    message = email_service.OUTBOX[0]
    assert message.to == EMAIL
    assert "/verify-email?token=" in message.text
    assert message.text.count("http") == 1


def test_the_link_points_at_the_dashboard_not_the_api(anonymous_client, override_settings) -> None:
    override_settings(frontend_base_url="https://app.example.org/")
    register(anonymous_client)
    assert "https://app.example.org/verify-email?token=" in email_service.OUTBOX[0].text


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
    assert register(anonymous_client).status_code == 201  # the person can ask for a new link


# ------------------------------------------------------------------ verifying


def test_login_is_blocked_until_the_email_is_verified(anonymous_client) -> None:
    register(anonymous_client)
    blocked = login(anonymous_client)
    assert blocked.status_code == 403
    assert blocked.json()["code"] == "email_not_verified"
    assert "set-cookie" not in blocked.headers


def test_a_wrong_password_never_reveals_that_the_account_is_unverified(anonymous_client) -> None:
    register(anonymous_client)
    response = login(anonymous_client, password="wrong password entirely")
    assert response.status_code == 401
    assert response.json() == {"detail": "Incorrect email or password"}


def test_verifying_with_the_emailed_token_unlocks_login(anonymous_client, clean_database) -> None:
    register(anonymous_client)
    response = anonymous_client.post("/api/auth/verify-email", json={"token": verification_token_for(EMAIL)})
    assert response.status_code == 200
    assert response.json()["email_verified"] is True
    assert "set-cookie" not in response.headers  # verifying does not sign in
    user = user_row(clean_database)
    assert user.email_verified is True and user.email_verified_at is not None
    assert login(anonymous_client).status_code == 200
    assert anonymous_client.get("/api/auth/me").json()["email_verified"] is True


def test_an_unknown_token_is_refused(anonymous_client) -> None:
    response = anonymous_client.post("/api/auth/verify-email", json={"token": "x" * 43})
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_token"


def test_the_token_works_for_the_account_it_was_sent_to_only(anonymous_client, clean_database) -> None:
    register(anonymous_client)
    register(anonymous_client, "second@example.com")
    anonymous_client.post("/api/auth/verify-email", json={"token": verification_token_for("second@example.com")})
    assert user_row(clean_database, "second@example.com").email_verified is True
    assert user_row(clean_database).email_verified is False


def test_an_expired_link_is_refused_and_does_not_verify(anonymous_client, clean_database) -> None:
    register(anonymous_client)
    token = verification_token_for(EMAIL)
    with clean_database.begin() as connection:
        connection.execute(text("UPDATE email_verification_tokens SET expires_at = now() - interval '1 minute'"))
    response = anonymous_client.post("/api/auth/verify-email", json={"token": token})
    assert response.status_code == 400
    assert response.json()["code"] == "token_expired"
    assert user_row(clean_database).email_verified is False


def test_a_link_expires_after_the_configured_hours(anonymous_client, clean_database, override_settings) -> None:
    override_settings(email_verification_hours=2)
    register(anonymous_client)
    with Session(clean_database) as session:
        row = session.exec(select(EmailVerificationToken)).one()
        assert timedelta(hours=1, minutes=59) < row.expires_at - row.created_at <= timedelta(hours=2)


def test_opening_the_link_twice_is_harmless(anonymous_client) -> None:
    register(anonymous_client)
    token = verification_token_for(EMAIL)
    assert anonymous_client.post("/api/auth/verify-email", json={"token": token}).status_code == 200
    assert anonymous_client.post("/api/auth/verify-email", json={"token": token}).status_code == 200


def test_a_used_token_cannot_verify_a_different_state(anonymous_client, clean_database) -> None:
    """A used token for an account that is somehow unverified again is dead."""
    register(anonymous_client)
    token = verification_token_for(EMAIL)
    anonymous_client.post("/api/auth/verify-email", json={"token": token})
    with clean_database.begin() as connection:
        connection.execute(text("UPDATE users SET email_verified = false"))
    assert anonymous_client.post("/api/auth/verify-email", json={"token": token}).status_code == 400


def test_tokens_are_stored_only_as_hashes(anonymous_client, clean_database) -> None:
    register(anonymous_client)
    token = verification_token_for(EMAIL)
    with Session(clean_database) as session:
        row = session.exec(select(EmailVerificationToken)).one()
    assert row.token_hash == security.hash_token(token)
    assert token not in row.token_hash


def test_a_verification_request_is_a_post_only(anonymous_client) -> None:
    """Link scanners fetch links with GET: that must not consume the token."""
    register(anonymous_client)
    token = verification_token_for(EMAIL)
    assert anonymous_client.get("/api/auth/verify-email", params={"token": token}).status_code == 405
    assert login(anonymous_client).status_code == 403


# ------------------------------------------------------------------- resending


def test_resend_sends_a_new_link_and_the_old_one_stops_working(anonymous_client) -> None:
    register(anonymous_client)
    old = verification_token_for(EMAIL)
    response = anonymous_client.post("/api/auth/resend-verification", json={"email": EMAIL})
    assert response.status_code == 202
    assert len(email_service.OUTBOX) == 2
    new = verification_token_for(EMAIL)
    assert new != old
    assert anonymous_client.post("/api/auth/verify-email", json={"token": old}).status_code == 400
    assert anonymous_client.post("/api/auth/verify-email", json={"token": new}).status_code == 200


def test_resend_gives_the_same_answer_for_every_address(anonymous_client, clean_database) -> None:
    register(anonymous_client)
    register(anonymous_client, "done@example.com")
    anonymous_client.post("/api/auth/verify-email", json={"token": verification_token_for("done@example.com")})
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
    override_settings(rate_limit_enabled=True, rate_limit_resend_email="2/3600")
    codes = [
        anonymous_client.post("/api/auth/resend-verification", json={"email": EMAIL}).status_code for _ in range(3)
    ]
    assert codes == [202, 202, 429]


def test_verify_attempts_are_rate_limited(anonymous_client, override_settings) -> None:
    override_settings(rate_limit_enabled=True, rate_limit_verify_ip="2/300")
    codes = [anonymous_client.post("/api/auth/verify-email", json={"token": "x" * 43}).status_code for _ in range(3)]
    assert codes == [400, 400, 429]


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
    email_service.send_verification_email(settings, to="a@example.com", token="tok")
    assert calls[0] == ("connect", "smtp.example.org", 587)
    assert ("starttls", True) in calls
    assert ("login", "mailer", "s3cret") in calls
    assert calls[-1][:2] == ("send", "a@example.com")


def test_smtp_errors_are_swallowed_and_logged_without_the_address(monkeypatch, override_settings, caplog) -> None:
    def boom(*args, **kwargs):
        raise smtplib.SMTPException("secret detail a@example.com")

    monkeypatch.setattr(smtplib, "SMTP", boom)
    settings = override_settings(email_backend="smtp", smtp_host="smtp.example.org")
    with caplog.at_level(logging.INFO):
        email_service.send_verification_email(settings, to="a@example.com", token="tok123")
    assert "Could not send email" in caplog.text
    assert "a@example.com" not in caplog.text and "tok123" not in caplog.text


def test_console_backend_prints_the_link(capsys, override_settings) -> None:
    settings = override_settings(email_backend="console")
    email_service.send_verification_email(settings, to="a@example.com", token="tok123")
    assert "verify-email?token=tok123" in capsys.readouterr().out


def test_the_link_is_not_written_to_the_log(anonymous_client, caplog) -> None:
    with caplog.at_level(logging.DEBUG):
        register(anonymous_client)
    token = verification_token_for(EMAIL)
    assert token not in caplog.text
    assert EMAIL not in caplog.text
