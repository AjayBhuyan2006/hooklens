"""Proving that a person owns the email address they registered with.

A random single-use token is emailed as a link. Only its hash is stored. A
new request replaces any earlier unused link. Format checks alone cannot prove
ownership; only receiving the message can.
"""

from datetime import datetime, timedelta

from sqlalchemy import delete
from sqlmodel import Session, select

from app.core import security
from app.core.config import Settings
from app.core.time import utc_now
from app.models.email_verification import EmailVerificationToken
from app.models.user import User


class InvalidVerificationTokenError(Exception):
    """Unknown, malformed or already used."""


class ExpiredVerificationTokenError(Exception):
    """Correct token, but older than EMAIL_VERIFICATION_HOURS."""


def create_token(db: Session, user: User, settings: Settings, *, now: datetime | None = None) -> str:
    """A fresh token for this user (earlier unused ones stop working)."""
    now = now or utc_now()
    db.exec(
        delete(EmailVerificationToken).where(
            EmailVerificationToken.user_id == user.id, EmailVerificationToken.used_at.is_(None)
        )
    )
    token = security.new_token()
    db.add(
        EmailVerificationToken(
            user_id=user.id,
            token_hash=security.hash_token(token),
            created_at=now,
            expires_at=now + timedelta(hours=settings.email_verification_hours),
        )
    )
    db.commit()
    return token


def verify(db: Session, token: str, *, now: datetime | None = None) -> User:
    """Mark the token's user as verified. Opening the link again after success
    is harmless (the user is already verified)."""
    now = now or utc_now()
    row = db.exec(
        select(EmailVerificationToken).where(EmailVerificationToken.token_hash == security.hash_token(token))
    ).first()
    if row is None:
        raise InvalidVerificationTokenError
    user = db.get(User, row.user_id)
    if user is None:
        raise InvalidVerificationTokenError
    if row.used_at is not None:
        if user.email_verified:
            return user
        raise InvalidVerificationTokenError
    if now >= row.expires_at:
        raise ExpiredVerificationTokenError
    row.used_at = now
    user.email_verified = True
    user.email_verified_at = now
    db.add(row)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user
