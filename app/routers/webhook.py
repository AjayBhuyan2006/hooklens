import logging

from fastapi import APIRouter, HTTPException, Request, status
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from app.core.secret_box import SecretBoxError
from app.core.time import utc_now
from app.routers.dependencies import SecretBoxDep, SessionDep, SettingsDep
from app.schemas.capture import CaptureResponse
from app.services import capture_service, hook_service, rate_limiter, signature_service

logger = logging.getLogger(__name__)

router = APIRouter(tags=["webhook"])

# One route handles all of these methods. Anything else gets 405.
WEBHOOK_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"]


SESSION_COOKIE_NAMES = frozenset(
    {"hooklens_session", "__host-hooklens_session", "hooklens_oauth", "__host-hooklens_oauth"}
)


def drop_session_cookie(headers: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Remove HookLens's own login cookie from a request's headers.

    A browser that opens a hook URL while signed in to the dashboard sends the
    login cookie along (cookies belong to the host name, whatever the path).
    Keeping it would store a working session token in the capture and could
    forward it to the relay destination. Other cookies are left alone.
    """
    cleaned: list[tuple[str, str]] = []
    for name, value in headers:
        if name.lower() == "cookie":
            kept = [
                pair
                for pair in (part.strip() for part in value.split(";"))
                if pair and pair.split("=", 1)[0].strip().lower() not in SESSION_COOKIE_NAMES
            ]
            if not kept:
                continue
            value = "; ".join(kept)
        cleaned.append((name, value))
    return cleaned


async def read_body_limited(request: Request, max_bytes: int) -> bytes:
    """Read the raw request body, refusing anything larger than max_bytes.

    Two checks protect memory:
    1. The Content-Length header is checked first, so an honest oversized
       request is refused without reading a single byte of it.
    2. The body is then read in chunks and counted, because the header can be
       missing (chunked uploads) or wrong. Reading stops at the limit.
    """
    declared_length = request.headers.get("content-length")
    if declared_length is not None:
        if not (declared_length.isascii() and declared_length.isdigit()):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, detail="Invalid Content-Length header"
            )
        if int(declared_length) > max_bytes:
            raise _payload_too_large(max_bytes)

    chunks: list[bytes] = []
    total_size = 0
    try:
        async for chunk in request.stream():
            total_size += len(chunk)
            if total_size > max_bytes:
                raise _payload_too_large(max_bytes)
            chunks.append(chunk)
    except ClientDisconnect:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, detail="Client disconnected while sending body"
        ) from None
    return b"".join(chunks)


def _payload_too_large(max_bytes: int) -> HTTPException:
    # The literal 413 is used on purpose: the name of this constant differs
    # between Starlette versions ("REQUEST_ENTITY_TOO_LARGE" vs "CONTENT_TOO_LARGE").
    return HTTPException(
        413,
        detail=f"Request body too large (limit is {max_bytes} bytes)",
    )


async def receive_webhook(
    token: str,
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
    secret_box: SecretBoxDep,
) -> CaptureResponse:
    """Capture any HTTP request sent to a hook's URL, and queue its delivery.

    The body is never parsed (no JSON or form validation), so any content
    type is accepted and stored exactly as received.

    Order of events (the sender only waits for these two steps):
      1. the request is saved as a Capture and, if the hook has a relay URL, a
         pending DeliveryJob, in ONE database transaction;
      2. the response goes back to the sender.
    Forwarding is done later by the separate worker process (python -m
    app.worker). This function never calls the destination, so the destination
    cannot slow down or change the response.
    """
    received_at = utc_now()

    # Database work is synchronous, so it runs in a worker thread instead of
    # blocking the event loop that is serving other requests.
    hook = await run_in_threadpool(
        hook_service.get_active_hook_by_token, session, token
    )
    # Read before the capture is committed (a commit expires loaded objects).
    relay_url = hook.relay_url
    signature_required = hook.signature_required
    encrypted_signing_secret = hook.signing_secret_encrypted
    hook_token = hook.token

    # Limit per hook (the token is hashed before it is used as a counter key).
    # It comes after the lookup so random guessed tokens create no counters.
    await run_in_threadpool(
        rate_limiter.enforce, session, settings, "webhook", rate_limiter.hashed(hook_token)
    )

    body = await read_body_limited(request, settings.max_body_bytes)

    if signature_required:
        _verify_signature(
            secret_box,
            encrypted_signing_secret,
            body,
            request.headers.getlist(signature_service.SIGNATURE_HEADER),
        )

    capture_id = await run_in_threadpool(
        capture_service.capture_request,
        session,
        hook,
        method=request.method,
        path=request.url.path,
        # The raw ASGI list keeps repeated headers; bytes are decoded as latin-1
        # (the HTTP standard), which can never fail.
        headers=drop_session_cookie(
            [
                (name.decode("latin-1"), value.decode("latin-1"))
                for name, value in request.headers.raw
            ]
        ),
        query_params=request.query_params.multi_items(),
        body=body,
        ip_address=request.client.host if request.client else None,
        received_at=received_at,
        # Sensitive headers are kept (encrypted) only if they will be relayed.
        secret_box=secret_box if relay_url else None,
        # The delivery job is saved in the same transaction as the capture.
        relay_url=relay_url,
        max_attempts=settings.delivery_max_attempts,
    )

    return CaptureResponse(capture_id=capture_id)


def _verify_signature(secret_box, encrypted_secret: str | None, body: bytes, header_values: list[str]) -> None:
    """Reject the request unless its HMAC signature matches the raw body.

    Fails CLOSED: if the secret cannot be read (no key, or the key changed), the
    request is refused with 503 instead of being accepted unchecked.
    """
    if secret_box is None or encrypted_secret is None:
        logger.error("A hook requires signatures but its signing secret cannot be read")
        raise HTTPException(503, detail="Signature verification is unavailable")
    try:
        secret = secret_box.decrypt(encrypted_secret)["secret"]
    except (SecretBoxError, KeyError):
        logger.error("A hook requires signatures but its signing secret cannot be decrypted")
        raise HTTPException(503, detail="Signature verification is unavailable") from None
    signature_service.verify(secret, body, header_values)  # raises SignatureError


# ONE handler serves every method. It is registered once per method (instead
# of a single multi-method route) only because FastAPI would otherwise give all
# methods the same OpenAPI operation id, which makes /docs invalid.
for _method in WEBHOOK_METHODS:
    router.add_api_route(
        "/hook/{token}",
        receive_webhook,
        methods=[_method],
        operation_id=f"receive_webhook_{_method.lower()}",
        response_model=CaptureResponse,
        summary="Receive a webhook",
        responses={
            400: {"description": "Invalid Content-Length or client disconnected"},
            401: {"description": "The hook requires a valid X-HookLens-Signature"},
            403: {"description": "The hook exists but is inactive"},
            404: {"description": "Unknown token (or the hook was deleted)"},
            413: {"description": "Request body larger than MAX_BODY_BYTES"},
            429: {"description": "Too many requests for this hook"},
            503: {"description": "Could not store the capture; the sender should retry"},
        },
    )
