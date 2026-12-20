"""Choosing a new password after forgetting the old one ("forgot password").

A random 6-digit code is emailed; only a keyed hash of it is stored. Whoever
reads the mailbox can reset the password, and nobody else should be able to, so
the code is guarded the same way as the sign-up code (see verification_service)
and is longer:
* it works for PASSWORD_RESET_MINUTES (10) only, and only once;
* it allows PASSWORD_RESET_MAX_ATTEMPTS (5) guesses, counted in ONE atomic SQL
  statement, then it is deleted and a new one must be requested;
* a stranger has about 5 chances in 1,000,000 per code, and the API limits both
  the guesses and the number of codes per address and per client.

A successful reset also: ends every login of that account everywhere (someone
who had stolen the old password is signed out), and confirms the email address
(the person just proved they can read that mailbox).
"""

import hmac
from datetime import datetime, timedelta

from sqlalchemy import delete, update
from sqlmodel import Session, select

from app.core import security
from app.core.config import Settings
from app.core.time import utc_now
from app.models.password_reset import PasswordResetCode
from app.models.user import User
from app.services import session_service


class InvalidResetCodeError(Exception):
    """Wrong, expired, used up or never issued: one error for all of them, so the
    answer does not reveal which addresses have accounts."""


def _secret(settings: Settings) -> str:
    return settings.auth_secret_key or ""


def can_reset(user: User | None) -> bool:
    """Only active accounts that sign in with a password get a code. (A Google-only
    account has no password to reset; it signs in with Google.)"""
    return bool(user and user.is_active and user.password_hash)


def create_code(db: Session, user: User, settings: Settings, *, now: datetime | None = None) -> str:
    """A fresh code for this user (earlier unused ones stop working)."""
    now = now or utc_now()
    db.exec(delete(PasswordResetCode).where(PasswordResetCode.user_id == user.id, PasswordResetCode.used_at.is_(None)))
    code = security.new_reset_code()
    db.add(
        PasswordResetCode(
            user_id=user.id,
            code_hash=security.hash_reset_code(_secret(settings), user.id, code),
            created_at=now,
            expires_at=now + timedelta(minutes=settings.password_reset_minutes),
        )
    )
    db.commit()
    return code


def reset(
    db: Session,
    user: User | None,
    code: str,
    new_password: str,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> User:
    """Set `new_password` if `code` is the user's current, unexpired code.

    `user` may be None (unknown email): the same error is raised, so the caller
    cannot tell the difference."""
    now = now or utc_now()
    if not can_reset(user):
        raise InvalidResetCodeError

    row = db.exec(
        select(PasswordResetCode)
        .where(PasswordResetCode.user_id == user.id, PasswordResetCode.used_at.is_(None))
        .order_by(PasswordResetCode.id.desc())
    ).first()
    if row is None or now >= row.expires_at:
        raise InvalidResetCodeError

    # Read what is needed from the row now: after the commit below, touching the
    # object would reload it, and another request may have deleted it by then.
    row_id, stored_hash = row.id, row.code_hash

    # Count this guess FIRST, atomically; go on only if we were still within the limit.
    counted = db.exec(
        update(PasswordResetCode)
        .where(PasswordResetCode.id == row_id, PasswordResetCode.attempts < settings.password_reset_max_attempts)
        .values(attempts=PasswordResetCode.attempts + 1)
        .returning(PasswordResetCode.attempts)
    ).first()
    db.commit()
    if counted is None:
        raise InvalidResetCodeError  # already used up
    attempts_made = counted[0]

    expected = security.hash_reset_code(_secret(settings), user.id, code)
    if not hmac.compare_digest(expected, stored_hash):
        if attempts_made >= settings.password_reset_max_attempts:
            db.exec(delete(PasswordResetCode).where(PasswordResetCode.id == row_id))
            db.commit()
        raise InvalidResetCodeError

    # Right code. Claim it with ONE statement ("mark used, but only if it is still
    # there and unused"), so the same code sent twice at once resets only once, and
    # a code that another request just destroyed is refused instead of crashing.
    claimed = db.exec(
        update(PasswordResetCode)
        .where(PasswordResetCode.id == row_id, PasswordResetCode.used_at.is_(None))
        .values(used_at=now)
        .returning(PasswordResetCode.id)
    ).first()
    if claimed is None:
        db.rollback()
        raise InvalidResetCodeError
    # Only now spend time hashing the new password.
    user.password_hash = security.hash_password(new_password)
    if not user.email_verified:
        user.email_verified = True
        user.email_verified_at = now
    db.add(user)
    # The code is used up, and so is any other waiting code for this user.
    db.exec(delete(PasswordResetCode).where(PasswordResetCode.user_id == user.id))
    db.commit()
    session_service.revoke_all(db, user.id, now=now)  # signs out every browser and device
    db.refresh(user)
    return user
