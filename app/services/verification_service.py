"""Proving that a person owns the email address they registered with.

A random 4-digit code is emailed. Only a keyed hash of it is stored. A new code
replaces any earlier unused one. Format checks alone cannot prove ownership;
only receiving the message can.

Four digits are easy to type but there are only 10,000 of them, so the safety
comes from limits, not from secrecy of the code:
* a code works for EMAIL_CODE_MINUTES (10) only;
* it allows EMAIL_CODE_MAX_ATTEMPTS (5) guesses, then it is deleted and a new one
  must be requested (which is rate limited and needs access to the mailbox);
* guesses are counted in ONE atomic SQL statement, so many parallel requests
  cannot sneak extra guesses in;
* the API also limits guesses per address and per client address.
A stranger therefore has about a 5 in 10,000 chance per code, and cannot get
more than 3 new codes an hour for one address.
"""

import hmac
from datetime import datetime, timedelta

from sqlalchemy import delete, update
from sqlmodel import Session, select

from app.core import security
from app.core.config import Settings
from app.core.time import utc_now
from app.models.email_verification import EmailVerificationToken
from app.models.user import User


class InvalidVerificationCodeError(Exception):
    """Wrong, expired, used up or never issued. One error for all of them, so
    the answer does not reveal which addresses have accounts."""


def _secret(settings: Settings) -> str:
    # create_app refuses to start without AUTH_SECRET_KEY, so it is set here.
    return settings.auth_secret_key or ""


def create_code(db: Session, user: User, settings: Settings, *, now: datetime | None = None) -> str:
    """A fresh code for this user (earlier unused ones stop working)."""
    now = now or utc_now()
    db.exec(
        delete(EmailVerificationToken).where(
            EmailVerificationToken.user_id == user.id, EmailVerificationToken.used_at.is_(None)
        )
    )
    code = security.new_code()
    db.add(
        EmailVerificationToken(
            user_id=user.id,
            token_hash=security.hash_code(_secret(settings), user.id, code),
            created_at=now,
            expires_at=now + timedelta(minutes=settings.email_code_minutes),
        )
    )
    db.commit()
    return code


def verify(db: Session, user: User | None, code: str, settings: Settings, *, now: datetime | None = None) -> User:
    """Mark the user as verified if `code` is their current, unexpired code.

    `user` may be None (unknown email): the same error is raised, after the same
    kind of work, so the caller cannot tell the difference."""
    now = now or utc_now()
    if user is None or user.email_verified or not user.is_active:
        raise InvalidVerificationCodeError

    row = db.exec(
        select(EmailVerificationToken)
        .where(EmailVerificationToken.user_id == user.id, EmailVerificationToken.used_at.is_(None))
        .order_by(EmailVerificationToken.id.desc())
    ).first()
    if row is None or now >= row.expires_at:
        raise InvalidVerificationCodeError

    # Read what is needed from the row now: after the commit below, touching the
    # object would reload it, and another request may have deleted it by then.
    row_id, stored_hash = row.id, row.token_hash

    # Count this guess FIRST, atomically, and only go on if we were still within
    # the limit. Two simultaneous guesses cannot both slip under it.
    counted = db.exec(
        update(EmailVerificationToken)
        .where(EmailVerificationToken.id == row_id, EmailVerificationToken.attempts < settings.email_code_max_attempts)
        .values(attempts=EmailVerificationToken.attempts + 1)
        .returning(EmailVerificationToken.attempts)
    ).first()
    db.commit()
    if counted is None:
        raise InvalidVerificationCodeError  # already used up
    attempts_made = counted[0]

    expected = security.hash_code(_secret(settings), user.id, code)
    if not hmac.compare_digest(expected, stored_hash):
        if attempts_made >= settings.email_code_max_attempts:
            # Last guess used: throw the code away; a new one has to be requested.
            db.exec(delete(EmailVerificationToken).where(EmailVerificationToken.id == row_id))
            db.commit()
        raise InvalidVerificationCodeError

    # Right code. Claim it with ONE statement ("mark used, but only if it is still
    # there and unused"). If another request destroyed or used it in the meantime
    # (its last wrong guess, or the same code sent twice at once) nothing matches
    # and the answer is the normal "invalid code", not a crash.
    claimed = db.exec(
        update(EmailVerificationToken)
        .where(EmailVerificationToken.id == row_id, EmailVerificationToken.used_at.is_(None))
        .values(used_at=now)
        .returning(EmailVerificationToken.id)
    ).first()
    if claimed is None:
        db.rollback()
        raise InvalidVerificationCodeError
    user.email_verified = True
    user.email_verified_at = now
    db.add(user)
    db.commit()
    db.refresh(user)
    return user
