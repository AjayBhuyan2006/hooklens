import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.core.error_handlers import register_exception_handlers
from app.core.http import TOTAL_COUNT_HEADER
from app.core.logging_config import configure_logging
from app.core.logging_filters import install_token_masking
from app.core.middleware import (
    ApiBodyLimitMiddleware,
    CsrfHeaderMiddleware,
    RequestIdMiddleware,
    SecurityHeadersMiddleware,
)
from app.routers import analytics, auth, captures, health, hooks, jobs, retention, webhook


def create_app() -> FastAPI:
    """Application factory: builds and configures the FastAPI app."""
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format)
    docs = settings.show_docs
    application = FastAPI(
        title=settings.app_name,
        description="Webhook Inspector & Relay Platform",
        version="1.0.0",
        debug=False,  # never show tracebacks to clients, in any environment
        # In production the interactive docs and the schema are off unless DOCS_ENABLED=true.
        docs_url="/docs" if docs else None,
        redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None,
    )

    if not settings.auth_secret_key:
        raise RuntimeError(
            "AUTH_SECRET_KEY is not set. Generate one with: "
            'python -c "import secrets; print(secrets.token_urlsafe(48))"'
        )
    if settings.relay_allow_private_destinations:
        logging.getLogger(__name__).warning(
            "RELAY_ALLOW_PRIVATE_DESTINATIONS is on: relays may call localhost and private "
            "networks. Use this for local development only."
        )

    install_token_masking()

    # Middleware order: the LAST one added is the OUTERMOST. Security headers
    # wrap everything, then CORS (so that even a refused request carries CORS
    # headers and the browser can show the real error), then the body limit
    # and the CSRF header check.
    application.add_middleware(CsrfHeaderMiddleware)
    application.add_middleware(ApiBodyLimitMiddleware, max_bytes=settings.api_max_body_bytes)
    # The dashboard (another origin, e.g. localhost:5173) calls this API with
    # its login cookie, so credentials are allowed. That is only safe because
    # the origins are an explicit list (never "*") and only these headers pass.
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-Requested-By"],
        expose_headers=[TOTAL_COUNT_HEADER, "X-Request-ID"],
    )
    application.add_middleware(SecurityHeadersMiddleware, hsts=settings.enable_hsts)
    # Outermost: every log line of a request, even one refused by a middleware, carries its id.
    application.add_middleware(RequestIdMiddleware)
    register_exception_handlers(application)

    # Register routers here.
    application.include_router(health.router)
    application.include_router(auth.router)
    application.include_router(hooks.router)
    application.include_router(captures.router)
    application.include_router(jobs.router)
    application.include_router(analytics.router)
    application.include_router(retention.router)
    application.include_router(webhook.router)

    return application


app = create_app()
