"""Password hashing and random tokens.

No cryptography is written here. Hashing is Argon2id from the argon2-cffi
library (the winner of the Password Hashing Competition and the current OWASP
recommendation). Random tokens come from the standard `secrets` module. Logins
are server-side sessions (services/session_service.py), not self-contained
tokens, so they can be revoked and can slide.
"""

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

# Library defaults (argon2-cffi follows RFC 9106's low-memory profile). They are
# stored inside each hash, so they can be raised later: old hashes still verify
# and are upgraded at the next login (see needs_rehash).
_hasher = PasswordHasher()

JWT_ALGORITHM = "HS256"


def hash_password(password: str) -> str:
    """The Argon2id hash, including a random salt and the cost parameters."""
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


# Verifying against this when an email is unknown makes "no such user" take as
# long as "wrong password", so response time does not reveal which emails exist.
DUMMY_HASH = hash_password("this is not a real password")


# --------------------------------------------------------------------------
# Random tokens (sessions, email links)
# --------------------------------------------------------------------------


def new_token() -> str:
    """A random token with 256 bits of entropy, safe to put in a cookie or URL."""
    return secrets.token_urlsafe(32)


def new_code() -> str:
    """A random 4-digit code ("0042" is possible), from the operating system's
    secure random source."""
    return f"{secrets.randbelow(10_000):04d}"


def hash_code(secret_key: str, user_id: int, code: str) -> str:
    """Keyed hash of a short code. A code has only 10,000 possible values, so a
    plain hash could be reversed in a blink by anyone who copied the database.
    Keying it with the server's secret (and the user id) means a database copy
    alone is not enough; the real protection is the limit on wrong guesses."""
    return hmac.new(secret_key.encode(), f"{user_id}:{code}".encode(), hashlib.sha256).hexdigest()


def new_reset_code() -> str:
    """A random 6-digit code for "forgot password" (longer than the 4-digit
    sign-up code because a stolen reset takes over a whole account)."""
    return f"{secrets.randbelow(1_000_000):06d}"


def hash_reset_code(secret_key: str, user_id: int, code: str) -> str:
    """Keyed hash of a reset code. The "reset:" prefix keeps it different from a
    sign-up code hash, so one kind of code can never match the other."""
    return hmac.new(secret_key.encode(), f"reset:{user_id}:{code}".encode(), hashlib.sha256).hexdigest()


def hash_token(token: str) -> str:
    """SHA-256 of a token. Tokens are random, so a plain fast hash is enough
    (unlike passwords there is nothing to guess); only the hash is stored, so
    a database leak does not hand out working sessions or verification links."""
    return hashlib.sha256(token.encode()).hexdigest()


# --------------------------------------------------------------------------
# The short-lived cookie that carries Google sign-in state between the redirect
# to Google and the callback. Signed (PyJWT, HMAC-SHA256), so it cannot be forged.
# --------------------------------------------------------------------------

_OAUTH_STATE_AUDIENCE = "hooklens-oauth-state"


def sign_oauth_state(claims: dict[str, str], *, secret: str, seconds: int, now: datetime | None = None) -> str:
    issued = now or datetime.now(UTC)
    payload = {**claims, "aud": _OAUTH_STATE_AUDIENCE, "iat": issued, "exp": issued + timedelta(seconds=seconds)}
    return jwt.encode(payload, secret, algorithm=JWT_ALGORITHM)


def read_oauth_state(value: str, *, secret: str) -> dict | None:
    try:
        return jwt.decode(
            value, secret, algorithms=[JWT_ALGORITHM], audience=_OAUTH_STATE_AUDIENCE,
            options={"require": ["exp", "iat"]},
        )
    except jwt.PyJWTError:
        return None
