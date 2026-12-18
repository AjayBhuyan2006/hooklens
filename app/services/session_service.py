"""Server-side login sessions with a sliding expiration.

How it works
------------
* Signing in creates a row in auth_sessions and puts a random token in an
  HttpOnly cookie. Only the token's hash is stored.
* Every authenticated API request looks the session up. If it is valid, the
  idle deadline (expires_at) is moved to "now + SESSION_IDLE_DAYS" (at most one
  write per SESSION_TOUCH_MINUTES) and the cookie is re-issued. So a user who
  keeps using HookLens stays signed in; one who stays away for the idle period
  is signed out.
* absolute_expires_at never moves: after SESSION_ABSOLUTE_DAYS the user signs in
  again whatever they do.
* Expiry is decided HERE, by the server's clock, on every request. A browser
  timer or a cookie lifetime is never trusted.
* Logout sets revoked_at, so the token stops working immediately everywhere.

"Activity" means an authenticated API request made by the dashboard, which only
happens when someone opens or uses it (it does not poll), so leaving a tab open
does not extend the session.
"""

import random
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, update
from sqlmodel import Session, select

from app.core import security
from app.core.config import Settings
from app.core.time import utc_now
from app.models.auth_session import AuthSession
from app.models.user import User
from app.repositories import user_repository

CLEANUP_PROBABILITY = 0.01
KEEP_EXPIRED_FOR = timedelta(days=7)


class SessionInvalidError(Exception):
    """No such session, revoked, or its user is gone or disabled."""


class SessionExpiredError(Exception):
    """The session existed but its idle or absolute deadline has passed."""


@dataclass
class Resolved:
    user: User
    session: AuthSession
    extended: bool  # the deadline moved: the cookie must be re-issued


def create(
    db: Session, user: User, settings: Settings, *, user_agent: str | None = None, now: datetime | None = None
) -> tuple[str, AuthSession]:
    """Start a session. Returns the raw token (for the cookie) and the row."""
    now = now or utc_now()
    token = security.new_token()
    row = AuthSession(
        user_id=user.id,
        token_hash=security.hash_token(token),
        created_at=now,
        last_seen_at=now,
        expires_at=now + timedelta(days=settings.session_idle_days),
        absolute_expires_at=now + timedelta(days=settings.session_absolute_days),
        user_agent=(user_agent or "")[:255] or None,
    )
    # The idle deadline can never pass the absolute one.
    row.expires_at = min(row.expires_at, row.absolute_expires_at)
    db.add(row)
    db.flush()
    _enforce_session_limit(db, user.id, settings, now)
    _maybe_cleanup(db, now)
    db.commit()
    db.refresh(row)
    return token, row


def resolve(db: Session, token: str, settings: Settings, *, now: datetime | None = None) -> Resolved:
    """The user and session behind a cookie token, sliding the deadline.

    Raises SessionInvalidError or SessionExpiredError.
    """
    now = now or utc_now()
    row = db.exec(select(AuthSession).where(AuthSession.token_hash == security.hash_token(token))).first()
    if row is None or row.revoked_at is not None:
        raise SessionInvalidError
    if now >= row.expires_at or now >= row.absolute_expires_at:
        raise SessionExpiredError
    user = user_repository.get_by_id(db, row.user_id)
    if user is None or not user.is_active:
        raise SessionInvalidError

    extended = False
    if now - row.last_seen_at >= timedelta(minutes=settings.session_touch_minutes):
        new_deadline = min(now + timedelta(days=settings.session_idle_days), row.absolute_expires_at)
        # One conditional UPDATE: a request that raced with a logout cannot
        # bring a revoked session back to life.
        result = db.exec(
            update(AuthSession)
            .where(AuthSession.id == row.id, AuthSession.revoked_at.is_(None))
            .values(last_seen_at=now, expires_at=new_deadline)
        )
        db.commit()
        if result.rowcount == 0:
            raise SessionInvalidError
        db.refresh(row)
        extended = True
    return Resolved(user=user, session=row, extended=extended)


def revoke_by_token(db: Session, token: str, *, now: datetime | None = None) -> None:
    """Log out one browser. Unknown tokens are ignored (logging out twice is fine)."""
    db.exec(
        update(AuthSession)
        .where(AuthSession.token_hash == security.hash_token(token), AuthSession.revoked_at.is_(None))
        .values(revoked_at=now or utc_now())
    )
    db.commit()


def revoke_all(db: Session, user_id: int, *, now: datetime | None = None) -> int:
    """Sign a user out everywhere. Returns how many sessions were ended."""
    result = db.exec(
        update(AuthSession)
        .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=now or utc_now())
    )
    db.commit()
    return result.rowcount


def cookie_max_age(settings: Settings) -> int:
    """Browser-side lifetime of the cookie, in seconds. One day longer than the
    idle period so that a returning user still presents the (now expired) cookie
    and can be told "your session has expired" instead of silently seeing a
    login page. The server's own deadline is what actually counts."""
    return (settings.session_idle_days + 1) * 86400


def _enforce_session_limit(db: Session, user_id: int, settings: Settings, now: datetime) -> None:
    live = db.exec(
        select(AuthSession)
        .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None), AuthSession.expires_at > now)
        .order_by(AuthSession.last_seen_at.desc())
    ).all()
    for old in live[settings.max_sessions_per_user :]:
        old.revoked_at = now
        db.add(old)


def _maybe_cleanup(db: Session, now: datetime) -> None:
    if random.random() < CLEANUP_PROBABILITY:
        cutoff = now - KEEP_EXPIRED_FOR
        db.exec(delete(AuthSession).where((AuthSession.expires_at < cutoff) | (AuthSession.revoked_at < cutoff)))
