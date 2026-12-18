"""Small ASGI middlewares for request limits and browser security headers."""

import json

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.request_context import new_request_id, reset_request_id, set_request_id

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

# The header the dashboard adds to every state-changing request (CSRF defence).
CSRF_HEADER = "x-requested-by"
CSRF_VALUE = "hooklens"


async def _send_json(send: Send, status: int, content: dict, extra_headers=()) -> None:
    body = json.dumps(content).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                *extra_headers,
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class CsrfHeaderMiddleware:
    """State-changing /api requests must carry "X-Requested-By: hooklens".

    Why: the login is a cookie, and browsers attach cookies to requests that
    another website triggers (CSRF). A page on another origin CAN send a form
    POST, but it cannot add a custom header without a CORS preflight, and
    the preflight is refused for origins that are not in CORS_ORIGINS. So
    requiring the header proves the request came from our own dashboard (or a
    script that deliberately set it). SameSite cookies are a second layer.

    The public webhook receiver (/hook/...) is not under /api and is not affected.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] in UNSAFE_METHODS and scope["path"].startswith("/api/"):
            headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
            if headers.get(CSRF_HEADER) != CSRF_VALUE:
                await _send_json(send, 403, {"detail": "Missing or wrong X-Requested-By header"})
                return
        await self.app(scope, receive, send)


class ApiBodyLimitMiddleware:
    """Refuse oversized JSON bodies on /api (webhooks have their own, larger limit).

    The Content-Length header is checked first. Because that header can be
    absent (chunked upload) or untruthful, the bytes actually received are
    counted too, and the request is cut off at the limit.
    """

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            await self.app(scope, receive, send)
            return

        for name, value in scope["headers"]:
            if name == b"content-length":
                if not value.isdigit() or int(value) > self.max_bytes:
                    await _send_json(send, 413, {"detail": "Request body too large"})
                    return

        received = 0
        too_large = False

        async def limited_receive() -> Message:
            nonlocal received, too_large
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    too_large = True
                    # Pretend the body ended: the app then fails to parse it,
                    # and we replace whatever it answers with a 413 below.
                    return {"type": "http.request", "body": b"", "more_body": False}
            return message

        started = False

        async def guarded_send(message: Message) -> None:
            nonlocal started
            if too_large and not started:
                started = True
                await _send_json(send, 413, {"detail": "Request body too large"})
                return
            if too_large:
                return
            started = True
            await send(message)

        await self.app(scope, limited_receive, guarded_send)


class RequestIdMiddleware:
    """Gives every request an id (see request_context), returned as X-Request-ID."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = next((v.decode("latin-1") for k, v in scope["headers"] if k == b"x-request-id"), None)
        request_id = new_request_id(incoming)
        token = set_request_id(request_id)

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [(k, v) for k, v in message.get("headers", []) if k.lower() != b"x-request-id"]
                headers.append((b"x-request-id", request_id.encode()))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            reset_request_id(token)


class SecurityHeadersMiddleware:
    """Adds protective response headers.

    * X-Content-Type-Options: nosniff     the browser must trust our content type
    * X-Frame-Options: DENY               no clickjacking by framing the API
    * Referrer-Policy: no-referrer        webhook URLs contain a secret token
    * Content-Security-Policy             the API serves JSON only, so nothing may load
    * Cache-Control: no-store (/api)      private data is not kept by caches
    * Strict-Transport-Security           only when ENABLE_HSTS=true (HTTPS)

    The interactive docs (/docs, /redoc) load scripts from a CDN, so they do not
    get the strict Content-Security-Policy.
    """

    def __init__(self, app: ASGIApp, hsts: bool = False) -> None:
        self.app = app
        self.hsts = hsts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        is_docs = path.startswith(("/docs", "/redoc"))

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}

                def add(name: bytes, value: str) -> None:
                    if name not in present:
                        headers.append((name, value.encode()))

                add(b"x-content-type-options", "nosniff")
                add(b"x-frame-options", "DENY")
                add(b"referrer-policy", "no-referrer")
                add(b"permissions-policy", "camera=(), microphone=(), geolocation=()")
                if not is_docs:
                    add(b"content-security-policy", "default-src 'none'; frame-ancestors 'none'")
                if path.startswith("/api/"):
                    add(b"cache-control", "no-store")
                if self.hsts:
                    add(b"strict-transport-security", "max-age=31536000; includeSubDomains")
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)
