"""Dependencies and path types shared by several routers."""

from typing import Annotated

from fastapi import Depends, Header, Path, Request, Response
from sqlmodel import Session

from app.core.config import Settings, get_settings
from app.core.secret_box import SecretBox
from app.database.connection import get_session
from app.models.hook import Hook
from app.models.user import User
from app.repositories import hook_repository
from app.services import session_service
from app.services.hook_service import HookNotFoundError

SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]



def csrf_header_for_docs(
    x_requested_by: Annotated[
        str,
        Header(
            alias="X-Requested-By",
            description="CSRF protection: must be `hooklens` on POST, PUT, PATCH and DELETE. "
            "It is enforced by a middleware; this parameter only makes Swagger UI send it.",
        ),
    ] = "hooklens",
) -> None:
    """Documentation only. The check itself is core.middleware.CsrfHeaderMiddleware."""


# Put on every /api router so that "Try it out" in Swagger UI includes the header.
API_ROUTER_DEPENDENCIES = [Depends(csrf_header_for_docs)]

# The upper bound matches a PostgreSQL integer, so huge ids give a 422
# instead of a database error.
HookId = Annotated[int, Path(ge=1, le=2_147_483_647)]
CaptureId = Annotated[int, Path(ge=1, le=2_147_483_647)]


def get_secret_box(settings: SettingsDep) -> SecretBox | None:
    """The encryption helper for relayed secrets, or None if no key is set."""
    return SecretBox.from_key(settings.relay_secret_key)


SecretBoxDep = Annotated[SecretBox | None, Depends(get_secret_box)]


# --------------------------------------------------------------------------
# Who is calling, and which hook they may touch
# --------------------------------------------------------------------------


class NotAuthenticatedError(Exception):
    """No valid login. Reported as HTTP 401. `code` is "session_expired" when
    the person HAD a session that ran out (so the dashboard can say so)."""

    def __init__(self, code: str | None = None) -> None:
        super().__init__(code)
        self.code = code


def cookie_name(settings: Settings) -> str:
    # The "__Host-" prefix makes browsers accept the cookie only if it is
    # Secure, set for the whole site and not shared with subdomains.
    return "__Host-hooklens_session" if settings.auth_cookie_secure else "hooklens_session"


def oauth_cookie_name(settings: Settings) -> str:
    return "__Host-hooklens_oauth" if settings.auth_cookie_secure else "hooklens_oauth"


def set_session_cookie(response: Response, token: str, settings: Settings) -> None:
    """The token travels in an HttpOnly cookie: JavaScript on the page can never
    read it, so a script injected by an XSS bug cannot steal it. Called at
    sign-in and again whenever the sliding deadline moves."""
    response.set_cookie(
        cookie_name(settings),
        token,
        max_age=session_service.cookie_max_age(settings),
        httponly=True,
        secure=settings.auth_cookie_secure,
        samesite=settings.auth_cookie_samesite,
        path="/",
    )


def clear_cookie(response: Response, name: str, settings: Settings) -> None:
    response.delete_cookie(
        name,
        path="/",
        httponly=True,
        secure=settings.auth_cookie_secure,
        samesite=settings.auth_cookie_samesite,
    )


def get_current_user(request: Request, response: Response, session: SessionDep, settings: SettingsDep) -> User:
    """The signed-in user, or HTTP 401. Used by every endpoint except
    registration, login and the public webhook receiver. Each call that finds a
    valid session also slides its expiry forward (see services/session_service.py)."""
    token = request.cookies.get(cookie_name(settings))
    if not token:
        raise NotAuthenticatedError
    try:
        resolved = session_service.resolve(session, token, settings)
    except session_service.SessionExpiredError:
        raise NotAuthenticatedError("session_expired") from None
    except session_service.SessionInvalidError:
        raise NotAuthenticatedError from None
    if resolved.extended:
        set_session_cookie(response, token, settings)
    return resolved.user


CurrentUser = Annotated[User, Depends(get_current_user)]


def get_owned_hook(hook_id: HookId, session: SessionDep, user: CurrentUser) -> Hook:
    """The hook from the URL, but only if it belongs to the signed-in user.

    Somebody else's hook gives exactly the same 404 as one that does not exist,
    so ids cannot be probed to learn what other people have.
    """
    hook = hook_repository.get_for_user(session, hook_id, user.id)
    if hook is None:
        raise HookNotFoundError(hook_id)
    return hook


OwnedHook = Annotated[Hook, Depends(get_owned_hook)]


def client_ip(request: Request, settings: Settings) -> str:
    """The caller's address, used as the rate limit subject.

    Without trusted proxies this is the TCP peer. Behind N trusted proxies it is
    the Nth entry from the RIGHT of X-Forwarded-For (the part a client cannot
    forge, because our own proxies appended it).
    """
    peer = request.client.host if request.client else "unknown"
    hops = settings.trusted_proxy_hops
    if hops:
        forwarded = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
        if len(forwarded) >= hops:
            return forwarded[-hops][:64]
    return peer
