"""Registration, login and finding the signed-in user.

Passwords are only ever handled by core/security.py (Argon2). This module
decides the rules around them.
"""

from typing import TYPE_CHECKING

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from app.core import security
from app.core.time import utc_now
from app.models.user import User
from app.repositories import user_repository

if TYPE_CHECKING:
    from app.services.google_oauth_service import GoogleProfile


class EmailAlreadyRegisteredError(Exception):
    pass


class AccountConflictError(Exception):
    """The Google account and the email belong to different existing accounts."""


def normalize_email(email: str) -> str:
    return email.strip().lower()


class EmailNotVerifiedError(Exception):
    """Right password, but the email address has not been confirmed yet."""


class AccountDisabledError(Exception):
    pass


def register(session: Session, *, email: str, password: str) -> User:
    """Create an UNVERIFIED account. Raises EmailAlreadyRegisteredError for a
    taken email (whether the owner registered with a password or with Google)."""
    email = normalize_email(email)
    if user_repository.get_by_email(session, email) is not None:
        raise EmailAlreadyRegisteredError(email)
    user = User(email=email, password_hash=security.hash_password(password), auth_provider="password")
    try:
        return user_repository.add(session, user)
    except IntegrityError:  # two simultaneous registrations: the database decides
        session.rollback()
        raise EmailAlreadyRegisteredError(email) from None


def authenticate(session: Session, *, email: str, password: str) -> User | None:
    """The user if email and password are right and the account is active.

    Unknown email, wrong password, a Google-only account (no password) and a
    disabled account all return None, and all take about the same time (an
    Argon2 check is always done). Raises EmailNotVerifiedError only AFTER the
    password was proven right, so it reveals nothing to a stranger.
    """
    user = user_repository.get_by_email(session, normalize_email(email))
    stored = user.password_hash if user and user.password_hash else security.DUMMY_HASH
    password_ok = security.verify_password(password, stored)
    if user is None or user.password_hash is None or not password_ok or not user.is_active:
        return None
    if security.needs_rehash(user.password_hash):  # cost settings were raised since
        user.password_hash = security.hash_password(password)
        user_repository.add(session, user)
    if not user.email_verified:
        raise EmailNotVerifiedError
    return user


def sign_in_with_google(session: Session, profile: "GoogleProfile") -> tuple[User, str]:
    """Find, link or create the account for a verified Google identity.

    Returns (user, outcome) where outcome is "login", "linked" or "created".

    Linking is safe because Google has verified that this person controls the
    email. The opposite danger is an attacker who registered the victim's email
    with a password BEFORE the victim ever signed in: the account would then
    carry the attacker's password. So when the existing account's email was
    never verified, its password is removed on linking.
    """
    now = utc_now()
    user = user_repository.get_by_google_id(session, profile.sub)
    outcome = "login"
    if user is None:
        user = user_repository.get_by_email(session, normalize_email(profile.email))
        if user is not None:
            if user.google_id and user.google_id != profile.sub:
                raise AccountConflictError  # this email is already tied to another Google account
            user.google_id = profile.sub
            if not user.email_verified:
                user.password_hash = None  # see the docstring
                user.email_verified = True
                user.email_verified_at = now
            outcome = "linked"
        else:
            user = User(
                email=normalize_email(profile.email),
                password_hash=None,
                auth_provider="google",
                google_id=profile.sub,
                email_verified=True,
                email_verified_at=now,
            )
            outcome = "created"
    if not user.is_active:
        raise AccountDisabledError
    if profile.name and not user.full_name:
        user.full_name = profile.name[:200]
    try:
        session.add(user)
        session.commit()
    except IntegrityError:  # two simultaneous first sign-ins: the second one finds the first
        session.rollback()
        existing = user_repository.get_by_google_id(session, profile.sub)
        if existing is None:
            raise AccountConflictError from None
        return existing, "login"
    session.refresh(user)
    return user, outcome
