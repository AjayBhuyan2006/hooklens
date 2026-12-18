import json
import logging

from fastapi import FastAPI, Request, status
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.config import get_settings
from app.core.problem import ApiProblem
from app.routers.dependencies import NotAuthenticatedError, clear_cookie, cookie_name
from app.services.capture_service import CaptureNotFoundError, CaptureStorageError
from app.services.hook_service import (
    HookInactiveError,
    HookNotFoundError,
    SigningSecretRequiredError,
)
from app.services.rate_limiter import RateLimitExceededError
from app.services.replay_service import InvalidOverrideError, ReplayNotAllowedError
from app.services.signature_service import SignatureError

logger = logging.getLogger(__name__)


def register_exception_handlers(application: FastAPI) -> None:
    """Translate service-layer errors into HTTP responses."""

    @application.exception_handler(NotAuthenticatedError)
    async def not_authenticated_handler(request: Request, exc: NotAuthenticatedError) -> JSONResponse:
        # Missing, forged and revoked logins all look the same. An EXPIRED session
        # says so, so the dashboard can show "Your session has expired".
        if exc.code == "session_expired":
            response = JSONResponse(
                status_code=401,
                content={"detail": "Your session has expired. Please log in again.", "code": "session_expired"},
            )
            clear_cookie(response, cookie_name(get_settings()), get_settings())
            return response
        return JSONResponse(status_code=401, content={"detail": "Not authenticated"})

    @application.exception_handler(ApiProblem)
    async def api_problem_handler(request: Request, exc: ApiProblem) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail, "code": exc.code})

    @application.exception_handler(RateLimitExceededError)
    async def rate_limit_handler(request: Request, exc: RateLimitExceededError) -> JSONResponse:
        return JSONResponse(
            status_code=429,
            content={"detail": "Too many requests. Try again later.", "retry_after": exc.retry_after},
            headers={"Retry-After": str(exc.retry_after)},
        )

    @application.exception_handler(SignatureError)
    async def signature_handler(request: Request, exc: SignatureError) -> JSONResponse:
        return JSONResponse(status_code=401, content={"detail": exc.message, "code": exc.code})

    @application.exception_handler(SigningSecretRequiredError)
    async def signing_secret_required_handler(
        request: Request, exc: SigningSecretRequiredError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={
                "detail": "Set a signing secret before turning signature verification on.",
                "code": "no_signing_secret",
            },
        )

    @application.exception_handler(Exception)
    async def unexpected_error_handler(request: Request, exc: Exception) -> JSONResponse:
        # Never show the client a stack trace, a SQL statement or a file path.
        # The type is logged (not the message, which can contain request data).
        logger.error("Unhandled %s on %s %s", type(exc).__name__, request.method, request.url.path)
        return JSONResponse(status_code=500, content={"detail": "Internal server error"})

    @application.exception_handler(HookNotFoundError)
    async def hook_not_found_handler(
        request: Request, exc: HookNotFoundError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"detail": "Hook not found"},
        )

    @application.exception_handler(CaptureNotFoundError)
    async def capture_not_found_handler(
        request: Request, exc: CaptureNotFoundError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"detail": "Capture not found"},
        )

    @application.exception_handler(HookInactiveError)
    async def hook_inactive_handler(
        request: Request, exc: HookInactiveError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={"detail": "Hook is inactive"},
        )

    @application.exception_handler(CaptureStorageError)
    async def capture_storage_handler(
        request: Request, exc: CaptureStorageError
    ) -> JSONResponse:
        # 5xx tells the sender (Stripe, GitHub, ...) to retry later.
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": "Could not store the webhook, please retry"},
        )

    @application.exception_handler(ReplayNotAllowedError)
    async def replay_not_allowed_handler(
        request: Request, exc: ReplayNotAllowedError
    ) -> JSONResponse:
        # 409: the request is fine, but the hook's current state forbids it.
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": exc.message, "code": exc.code},
        )

    @application.exception_handler(InvalidOverrideError)
    async def invalid_override_handler(
        request: Request, exc: InvalidOverrideError
    ) -> JSONResponse:
        # Same shape as FastAPI's own 422, so the dashboard reads it the same
        # way. Only the header NAME is echoed, never the value.
        location = ["body", "header_overrides"] + ([exc.header] if exc.header else [])
        return JSONResponse(
            # The literal 422 avoids a constant whose name differs between versions.
            status_code=422,
            content={"detail": [{"type": "value_error", "loc": location, "msg": exc.message}]},
        )

    @application.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError):
        response = await request_validation_exception_handler(request, exc)
        # FastAPI echoes the rejected input in every error. That input can be a
        # password, a signing secret or a header value typed into a replay, and
        # error bodies end up in browser tools and proxy logs. So it is never sent
        # back: the field name and the message are enough.
        body = json.loads(response.body)
        for item in body.get("detail", []):
            item.pop("input", None)
            item.pop("ctx", None)
        return JSONResponse(status_code=response.status_code, content=body)
