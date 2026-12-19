import logging
from urllib.parse import urlencode

from email_validator import EmailNotValidError, validate_email
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse

from app.core.problem import ApiProblem
from app.models.user import User
from app.repositories import user_repository
from app.routers.dependencies import (
    API_ROUTER_DEPENDENCIES,
    CurrentUser,
    SessionDep,
    SettingsDep,
    clear_cookie,
    client_ip,
    cookie_name,
    oauth_cookie_name,
    set_session_cookie,
)
from app.schemas.auth import (
    ForgotPasswordRequest,
    LoginRequest,
    ProvidersRead,
    RegisterRequest,
    RegisterResponse,
    ResendVerificationRequest,
    ResetPasswordRequest,
    UserRead,
    VerifyEmailRequest,
)
from app.services import (
    auth_service,
    email_service,
    google_oauth_service,
    password_reset_service,
    rate_limiter,
    session_service,
    verification_service,
)

logger = logging.getLogger("hooklens.auth")
router = APIRouter(prefix="/api/auth", tags=["auth"], dependencies=API_ROUTER_DEPENDENCIES)


def user_read(user: User) -> UserRead:
    methods = (["password"] if user.password_hash else []) + (["google"] if user.google_id else [])
    return UserRead(
        id=user.id,
        email=user.email,
        created_at=user.created_at,
        email_verified=user.email_verified,
        full_name=user.full_name,
        sign_in_methods=methods,
    )


def _start_session(response: Response, request: Request, session, user: User, settings) -> None:
    token, _ = session_service.create(session, user, settings, user_agent=request.headers.get("user-agent"))
    set_session_cookie(response, token, settings)


def _send_verification(session, user: User, settings, background: BackgroundTasks) -> None:
    code = verification_service.create_code(session, user, settings)
    background.add_task(email_service.send_verification_email, settings, to=user.email, code=code)


# --------------------------------------------------------------------------
# Email and password
# --------------------------------------------------------------------------


@router.post("/register", response_model=RegisterResponse, status_code=status.HTTP_201_CREATED)
def register(
    payload: RegisterRequest,
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
    background: BackgroundTasks,
) -> RegisterResponse:
    """Create an account and email a 4-digit verification code. Nobody is signed in
    until the address has been confirmed with that code."""
    rate_limiter.enforce(session, settings, "register_ip", client_ip(request, settings))
    try:
        # Syntax is already checked. This also asks DNS whether the domain can
        # receive mail, which rejects made-up domains.
        validate_email(str(payload.email), check_deliverability=settings.email_check_deliverability)
    except EmailNotValidError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=[{"loc": ["body", "email"], "msg": "This email address cannot receive mail", "type": "value_error"}],
        ) from None
    try:
        user = auth_service.register(session, email=payload.email, password=payload.password)
    except auth_service.EmailAlreadyRegisteredError:
        # Saying so tells a stranger that this email has an account. That is the
        # usual trade-off for a clear message; registration is rate limited.
        raise HTTPException(status.HTTP_409_CONFLICT, detail="An account with this email already exists") from None
    _send_verification(session, user, settings, background)
    return RegisterResponse(email=user.email)


@router.post("/verify-email", response_model=UserRead)
def verify_email(
    payload: VerifyEmailRequest,
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
) -> UserRead:
    """Confirm an address with the 4-digit code from the email and sign the person
    in, so they land on the dashboard without typing the password again.

    Wrong, expired and used-up codes (and unknown addresses) all get the same
    answer. A session is only ever started by the code that FIRST confirms an
    account (verify refuses a verified account), so a code can never be used to
    sign in to an established account."""
    email = auth_service.normalize_email(payload.email)
    rate_limiter.enforce(session, settings, "verify_ip", client_ip(request, settings))
    rate_limiter.enforce(session, settings, "verify_email", rate_limiter.hashed(email))
    user = user_repository.get_by_email(session, email)
    try:
        user = verification_service.verify(session, user, payload.code, settings)
    except verification_service.InvalidVerificationCodeError:
        raise ApiProblem(
            400, "That code is not correct, or it has expired. Check the email or ask for a new code.", "invalid_code"
        ) from None
    _start_session(response, request, session, user, settings)
    return user_read(user)


@router.post("/resend-verification", status_code=status.HTTP_202_ACCEPTED)
def resend_verification(
    payload: ResendVerificationRequest,
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
    background: BackgroundTasks,
) -> dict:
    """Send a new code. The answer is the same whether or not the address has an
    account (so this cannot be used to find out who is registered). One code per
    minute and three per hour for each address, whether or not it exists."""
    email_key = rate_limiter.hashed(auth_service.normalize_email(payload.email))
    rate_limiter.enforce(session, settings, "resend_ip", client_ip(request, settings))
    rate_limiter.enforce(session, settings, "resend_cooldown", email_key)
    rate_limiter.enforce(session, settings, "resend_email", email_key)
    user = user_repository.get_by_email(session, auth_service.normalize_email(payload.email))
    if user and user.is_active and user.password_hash and not user.email_verified:
        _send_verification(session, user, settings, background)
    return {"detail": "If this address has an unverified account, a new code is on its way."}


@router.post("/forgot-password", status_code=status.HTTP_202_ACCEPTED)
def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
    background: BackgroundTasks,
) -> dict:
    """Email a 6-digit reset code if this address has a password account.

    The answer is the same whether or not the address has an account, so this
    cannot be used to find out who is registered. Per address: one code a minute
    and three an hour (counted whether or not the account exists)."""
    email = auth_service.normalize_email(payload.email)
    email_key = rate_limiter.hashed(email)
    rate_limiter.enforce(session, settings, "forgot_ip", client_ip(request, settings))
    rate_limiter.enforce(session, settings, "forgot_cooldown", email_key)
    rate_limiter.enforce(session, settings, "forgot_email", email_key)
    user = user_repository.get_by_email(session, email)
    if password_reset_service.can_reset(user):
        code = password_reset_service.create_code(session, user, settings)
        background.add_task(email_service.send_password_reset_email, settings, to=user.email, code=code)
    return {"detail": "If this address has an account, a reset code is on its way."}


@router.post("/reset-password", response_model=UserRead)
def reset_password(
    payload: ResetPasswordRequest,
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
) -> UserRead:
    """Choose a new password with the 6-digit code from the email, then sign in.

    Every other login of the account is ended. Wrong, expired and used-up codes
    (and unknown addresses) all get the same answer."""
    email = auth_service.normalize_email(payload.email)
    rate_limiter.enforce(session, settings, "reset_ip", client_ip(request, settings))
    rate_limiter.enforce(session, settings, "reset_email", rate_limiter.hashed(email))
    user = user_repository.get_by_email(session, email)
    try:
        user = password_reset_service.reset(session, user, payload.code, payload.new_password, settings)
    except password_reset_service.InvalidResetCodeError:
        raise ApiProblem(
            400, "That code is not correct, or it has expired. Check the email or ask for a new code.", "invalid_code"
        ) from None
    _start_session(response, request, session, user, settings)
    return user_read(user)


@router.post("/login", response_model=UserRead)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
) -> UserRead:
    """Check email and password and start a session."""
    rate_limiter.enforce(session, settings, "login_ip", client_ip(request, settings))
    rate_limiter.enforce(
        session, settings, "login_email", rate_limiter.hashed(auth_service.normalize_email(payload.email))
    )
    try:
        user = auth_service.authenticate(session, email=payload.email, password=payload.password)
    except auth_service.EmailNotVerifiedError:
        raise ApiProblem(
            403, "Confirm your email address first. Enter the 4-digit code we emailed you.", "email_not_verified"
        ) from None
    if user is None:
        # The same answer for an unknown email, a wrong password and a disabled account.
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Incorrect email or password")
    _start_session(response, request, session, user, settings)
    return user_read(user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, session: SessionDep, settings: SettingsDep) -> Response:
    """End this browser's session on the SERVER (the token stops working at
    once, even if somebody copied it) and delete the cookie. Safe to call twice."""
    token = request.cookies.get(cookie_name(settings))
    if token:
        session_service.revoke_by_token(session, token)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_cookie(response, cookie_name(settings), settings)
    return response


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
def logout_all(user: CurrentUser, session: SessionDep, settings: SettingsDep) -> Response:
    """Sign out everywhere (every browser and device)."""
    session_service.revoke_all(session, user.id)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_cookie(response, cookie_name(settings), settings)
    return response


@router.get("/me", response_model=UserRead)
def me(user: CurrentUser) -> UserRead:
    """Who is signed in. The dashboard calls this when it starts; like any
    authenticated request it keeps the session alive."""
    return user_read(user)


@router.get("/providers", response_model=ProvidersRead)
def providers(settings: SettingsDep) -> ProvidersRead:
    """Which sign-in options are configured (the dashboard hides the rest)."""
    return ProvidersRead(google=google_oauth_service.is_configured(settings))


# --------------------------------------------------------------------------
# Google
# --------------------------------------------------------------------------


def _require_google(settings) -> None:
    if not google_oauth_service.is_configured(settings):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Google sign-in is not configured")


@router.get("/google/login", include_in_schema=True)
def google_login(request: Request, session: SessionDep, settings: SettingsDep) -> RedirectResponse:
    """Send the browser to Google. Open this URL with a normal link (not fetch)."""
    _require_google(settings)
    rate_limiter.enforce(session, settings, "google_ip", client_ip(request, settings))
    url, state_cookie = google_oauth_service.start(settings)
    response = RedirectResponse(url, status_code=status.HTTP_302_FOUND)
    response.set_cookie(
        oauth_cookie_name(settings),
        state_cookie,
        max_age=google_oauth_service.STATE_LIFETIME_SECONDS,
        httponly=True,
        secure=settings.auth_cookie_secure,
        samesite="lax",  # must be sent when Google redirects back to us
        path="/",
    )
    return response


@router.get("/google/callback")
def google_callback(
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    """Google sends the browser back here. Every outcome is a redirect to the
    dashboard: to "/" when signed in, to "/login?error=..." otherwise."""
    _require_google(settings)
    rate_limiter.enforce(session, settings, "google_ip", client_ip(request, settings))
    base = settings.frontend_base_url.rstrip("/")

    def failed(reason: str) -> RedirectResponse:
        response = RedirectResponse(f"{base}/login?{urlencode({'error': reason})}", status_code=status.HTTP_302_FOUND)
        clear_cookie(response, oauth_cookie_name(settings), settings)
        return response

    if error:  # for example the person pressed "Cancel" on Google's page
        return failed("google_denied")
    if not code or not state:
        logger.warning("Google sign-in failed: callback without code or state")
        return failed("google_failed")
    try:
        profile = google_oauth_service.finish(
            settings, code=code, state=state, state_cookie=request.cookies.get(oauth_cookie_name(settings))
        )
        user, outcome = auth_service.sign_in_with_google(session, profile)
    except google_oauth_service.GoogleSignInError as problem:
        logger.warning("Google sign-in failed: %s (%s)", problem.code, problem.reason or "no detail")
        return failed(problem.code)
    except auth_service.AccountDisabledError:
        return failed("account_disabled")
    except auth_service.AccountConflictError:
        return failed("account_conflict")
    logger.info("Google sign-in: %s", outcome)  # the outcome only: no email, no ids
    response = RedirectResponse(f"{base}/", status_code=status.HTTP_302_FOUND)
    clear_cookie(response, oauth_cookie_name(settings), settings)
    _start_session(response, request, session, user, settings)
    return response
