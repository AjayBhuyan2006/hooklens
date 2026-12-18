"""Sign in with Google (OpenID Connect, authorization code flow with PKCE).

The flow
--------
1. /api/auth/google/login builds a Google URL with three random values:
   `state` (ties the answer to THIS browser, defeating login CSRF), `nonce`
   (ties the ID token to this request, defeating replay) and a PKCE
   `code_challenge` (the matching `code_verifier` stays with us, so a stolen
   authorization code is useless). They are kept in a short-lived signed
   HttpOnly cookie and the browser is redirected to Google.
2. The person chooses their account on Google's own page. HookLens never sees
   or asks for a Google password.
3. Google redirects back with `code` and `state`. We check `state` against the
   cookie, then exchange the code for tokens server-to-server (using the client
   secret, which never reaches the browser).
4. The ID token is verified with Google's public keys (signature, issuer,
   audience = our client id, expiry, nonce). We only trust `sub` and `email`
   from a VERIFIED token and only if Google says the email is verified.

Verification of signatures is done by PyJWT; nothing is hand-written.
"""

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx
import jwt
from jwt import PyJWKClient

from app.core import security
from app.core.config import Settings

AUTHORIZATION_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS = ["https://accounts.google.com", "accounts.google.com"]
# Allowed difference between this computer's clock and Google's when checking the token's
# iat/exp times. Many PCs (Windows especially) run a few minutes off. The token was just
# received over TLS from Google and is also bound to our nonce, so this costs nothing.
CLOCK_SKEW_SECONDS = 300
STATE_LIFETIME_SECONDS = 600


class GoogleSignInError(Exception):
    """Any problem with the Google flow. `code` is a short word the dashboard shows."""

    def __init__(self, code: str, reason: str = "") -> None:
        super().__init__(code)
        self.code = code
        # For the server log only (the browser just sees `code`). It is built from
        # fixed words, exception class names and Google's own short error code
        # (for example "invalid_client"): never a secret, token, email or id.
        self.reason = reason


@dataclass
class GoogleProfile:
    sub: str
    email: str
    name: str | None


def is_configured(settings: Settings) -> bool:
    return bool(settings.google_client_id and settings.google_client_secret)


def redirect_uri(settings: Settings) -> str:
    return settings.google_redirect_uri or f"{settings.public_base_url.rstrip('/')}/api/auth/google/callback"


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def start(settings: Settings) -> tuple[str, str]:
    """(URL to send the browser to, value of the signed state cookie)."""
    state, nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    cookie = security.sign_oauth_state(
        {"state": state, "nonce": nonce, "cv": verifier},
        secret=settings.auth_secret_key,
        seconds=STATE_LIFETIME_SECONDS,
    )
    query = urlencode(
        {
            "client_id": settings.google_client_id,
            "redirect_uri": redirect_uri(settings),
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "nonce": nonce,
            "code_challenge": _challenge(verifier),
            "code_challenge_method": "S256",
            "prompt": "select_account",  # always let the person pick the account
        }
    )
    return f"{AUTHORIZATION_URL}?{query}", cookie


# Replaced by tests, so no real request ever leaves the test run.
def _http_client() -> httpx.Client:
    return httpx.Client(timeout=10, trust_env=False, follow_redirects=False)


_jwks_client: PyJWKClient | None = None


def _signing_key(id_token: str):
    global _jwks_client
    if _jwks_client is None:
        _jwks_client = PyJWKClient(JWKS_URL, cache_keys=True, lifespan=3600, timeout=10)
    return _jwks_client.get_signing_key_from_jwt(id_token).key


def _google_error(response: httpx.Response) -> str:
    """Google's short error word from a failed token request, or "unknown"."""
    try:
        word = str(response.json().get("error", ""))
    except ValueError:
        return "unknown"
    return word if word.replace("_", "").isalnum() and len(word) <= 40 else "unknown"


def finish(settings: Settings, *, code: str, state: str, state_cookie: str | None) -> GoogleProfile:
    """Complete the sign-in. Raises GoogleSignInError."""
    saved = security.read_oauth_state(state_cookie, secret=settings.auth_secret_key) if state_cookie else None
    if saved is None or not hmac.compare_digest(str(saved.get("state", "")), state):
        raise GoogleSignInError("google_failed", "state_cookie_missing_expired_or_different")

    try:
        with _http_client() as client:
            response = client.post(
                TOKEN_URL,
                data={
                    "code": code,
                    "client_id": settings.google_client_id,
                    "client_secret": settings.google_client_secret,
                    "redirect_uri": redirect_uri(settings),
                    "grant_type": "authorization_code",
                    "code_verifier": saved["cv"],
                },
            )
        if response.status_code != 200:
            raise GoogleSignInError("google_failed", f"token_endpoint_{response.status_code}_{_google_error(response)}")
        id_token = response.json().get("id_token")
        if not id_token:
            raise GoogleSignInError("google_failed", "token_response_without_id_token")
        claims = jwt.decode(
            id_token,
            _signing_key(id_token),
            algorithms=["RS256"],
            audience=settings.google_client_id,
            issuer=ISSUERS,
            leeway=CLOCK_SKEW_SECONDS,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )
    except GoogleSignInError:
        raise
    except (httpx.HTTPError, jwt.PyJWTError, ValueError) as problem:
        # PyJWKClientError means Google's public keys could not be fetched.
        raise GoogleSignInError("google_failed", f"{type(problem).__name__}") from None

    if not hmac.compare_digest(str(claims.get("nonce", "")), str(saved["nonce"])):
        raise GoogleSignInError("google_failed", "nonce_mismatch")
    email = claims.get("email")
    # Google sends a boolean, but some libraries and old tokens use the string "true".
    if not email or claims.get("email_verified") not in (True, "true"):
        raise GoogleSignInError("google_unverified_email")
    return GoogleProfile(sub=str(claims["sub"]), email=str(email), name=claims.get("name"))
