"""Sending ONE delivery attempt to a hook's relay URL.

This module knows how to build the outgoing request and perform the HTTP call,
and nothing about queues or retries. It is called by the worker
(job_processor.py), which decides when to call it and what to do with the
outcome:

    send_attempt()  ->  AttemptOutcome  (never raises for network problems)

Until Phase 6 this code ran inside FastAPI BackgroundTasks. Since Phase 7 the
API never forwards anything itself: it only stores jobs (job_service.py), and
a separate worker process sends them.
"""

import logging
import socket
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from urllib.parse import quote, urlencode, urlsplit, urlunsplit

import httpx
from sqlmodel import Session

from app.core.config import Settings
from app.core.secret_box import SecretBox, SecretBoxError
from app.models.capture import Capture
from app.repositories import capture_repository, delivery_repository, job_repository
from app.schemas.delivery import DeliveryAttemptRead, DeliveryJobRead
from app.services import capture_service, relay_security, retry_policy
from app.services.capture_service import REDACTED_VALUE, is_sensitive_header
from app.services.safe_transport import SafeHTTPTransport

logger = logging.getLogger(__name__)

# How much of the destination's reply is kept (bytes read from the network).
RESPONSE_PREVIEW_BYTES = 2048
MAX_ERROR_LENGTH = 500

# RFC 9110 hop-by-hop headers: they describe ONE connection, not the message,
# so a relay must not pass them on. proxy-authorization is also one of them.
HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "proxy-connection",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)
# Describes the ORIGINAL sender's connection or is recalculated by the HTTP
# client for the new request (Host, Content-Length). Forwarding stale values
# would corrupt the request. accept-encoding is dropped because the relay asks
# for an uncompressed reply itself (see below).
DO_NOT_FORWARD_HEADERS = HOP_BY_HOP_HEADERS | {"host", "content-length", "accept-encoding"}

# Headers HookLens adds itself. Anything with this prefix that the original
# sender included is dropped, so a sender cannot forge a delivery id.
HOOKLENS_HEADER_PREFIX = "x-hooklens-"

Resolver = relay_security.Resolver
SessionFactory = Callable[[], Session]


# --------------------------------------------------------------------------
# Building the outgoing request (pure functions, easy to unit test)
# --------------------------------------------------------------------------


def build_forward_headers(
    stored_headers: dict[str, str],
    secrets: dict[str, str],
    overrides: dict[str, str] | None = None,
    hooklens_headers: Sequence[tuple[str, str]] = (),
) -> list[tuple[str, str]]:
    """Choose the headers to send to the destination.

    `stored_headers` is what the capture holds (names lower-case, sensitive
    values "[REDACTED]"). `secrets` maps sensitive names to their real values;
    it is empty when no key is configured, in which case sensitive headers are
    left out rather than forwarded as the useless text "[REDACTED]".

    `overrides` (replay only) are values typed by the person for this one
    attempt. They win over both the stored and the secret value. Names are
    lower-case and already validated by replay_service.

    `hooklens_headers` are the identifiers HookLens adds (see send_attempt).
    """
    # A Connection header may name extra headers that are hop-by-hop too.
    extra_hop_by_hop = {
        token.strip().lower()
        for token in stored_headers.get("connection", "").split(",")
        if token.strip()
    }
    forwarded: list[tuple[str, str]] = []
    for name, value in stored_headers.items():
        if (
            name in DO_NOT_FORWARD_HEADERS
            or name in extra_hop_by_hop
            or name.startswith(HOOKLENS_HEADER_PREFIX)
        ):
            continue
        if is_sensitive_header(name) and value == REDACTED_VALUE:
            if name in secrets:
                forwarded.append((name, secrets[name]))
            continue
        forwarded.append((name, value))
    if overrides:
        forwarded = [(name, value) for name, value in forwarded if name not in overrides]
        forwarded.extend(overrides.items())
    forwarded.extend(hooklens_headers)
    # Ask for an uncompressed reply so the preview can be read safely.
    forwarded.append(("accept-encoding", "identity"))
    return forwarded


def build_destination_url(relay_url: str, query_params: dict[str, list[str]]) -> str:
    """The relay URL plus the original request's query parameters.

    Parameters already in the relay URL are kept; the original ones are added
    after them (repeated names and empty values included). A fragment (#...)
    is never sent over HTTP, so it is dropped.
    """
    parts = urlsplit(relay_url)
    pairs = [(name, value) for name, values in query_params.items() for value in values]
    extra = urlencode(pairs, quote_via=quote)
    query = "&".join(part for part in (parts.query, extra) if part)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))


def make_preview(raw: bytes, *, truncated: bool, content_encoding: str | None) -> str | None:
    """A short, safe-to-display piece of the destination's reply."""
    if not raw:
        return None
    if content_encoding and content_encoding.lower() != "identity":
        return f"[{content_encoding} encoded reply not shown]"
    try:
        text = raw.decode("utf-8", errors="strict" if not truncated else "ignore")
    except UnicodeDecodeError:
        return "[binary reply not shown]"
    if "\x00" in text:
        return "[binary reply not shown]"
    return text + ("…" if truncated else "")


# --------------------------------------------------------------------------
# Sending one attempt
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class AttemptOutcome:
    """What happened in one attempt. Plain data, nothing secret in it."""

    success: bool
    failure_kind: str | None  # one of retry_policy.FAILURE_*; None on success
    status_code: int | None
    preview: str | None
    error: str | None
    duration_ms: int


def _failure(kind: str, error: str, started: float, **extra) -> AttemptOutcome:
    return AttemptOutcome(
        success=False,
        failure_kind=kind,
        status_code=extra.get("status_code"),
        preview=extra.get("preview"),
        error=error[:MAX_ERROR_LENGTH],
        duration_ms=int((time.perf_counter() - started) * 1000),
    )


def _describe_failure(exc: Exception, timeout: float) -> tuple[str, str]:
    """(failure kind, message for the dashboard). Fixed wording on purpose:
    exception text from the HTTP library can contain URLs or other details."""
    if isinstance(exc, httpx.TimeoutException):
        return retry_policy.FAILURE_TIMEOUT, f"The destination did not respond within {timeout:g} seconds."
    if isinstance(exc, httpx.ConnectError):
        return (
            retry_policy.FAILURE_CONNECTION,
            "Could not connect to the destination (refused, unreachable, or a TLS error).",
        )
    if isinstance(exc, httpx.InvalidURL | httpx.UnsupportedProtocol):
        return retry_policy.FAILURE_INVALID, "The destination address is not valid."
    if isinstance(exc, httpx.RequestError):
        return retry_policy.FAILURE_CONNECTION, f"The request failed ({type(exc).__name__})."
    return retry_policy.FAILURE_UNEXPECTED, "Unexpected error while relaying the request."


def send_attempt(
    session_factory: SessionFactory,
    *,
    capture_id: int,
    destination_url: str,
    delivery_id: str,
    job_attempt: int,
    encrypted_overrides: str | None,
    settings: Settings,
    secret_box: SecretBox | None,
    transport: httpx.BaseTransport | None = None,
    resolver: Resolver | None = None,
) -> AttemptOutcome:
    """Send the captured request once and report what happened.

    Network problems become an AttemptOutcome; they are never raised. A
    database problem while loading the capture IS raised: it is not the
    destination's fault, and the job's lease will simply expire so that
    another worker tries again.

    Besides the original headers, three identifiers are sent so that the
    destination can recognise a repeated delivery (see "Delivery guarantees"
    in the README):
      X-HookLens-Event-Id     the capture id; the same for the first
                              delivery, every retry and every replay;
      X-HookLens-Delivery-Id  the job's UUID; the same for every retry of one
                              job (a replay is a new job, so a new value);
      X-HookLens-Attempt      1 for the first try, 2 for the first retry, ...
    """
    started = time.perf_counter()
    # Short database session: copy what is needed, release the connection
    # before the slow network call.
    with session_factory() as session:
        capture = session.get(Capture, capture_id)
        if capture is None:
            return _failure(
                retry_policy.FAILURE_UNEXPECTED, "The captured request no longer exists.", started
            )
        method = capture.method
        body = capture.body
        destination = build_destination_url(destination_url, capture.query_params)
        stored_headers = dict(capture.headers)
        encrypted_secrets = capture.relay_secrets
    timeout = settings.relay_timeout_seconds

    secrets: dict[str, str] = {}
    overrides: dict[str, str] = {}
    if secret_box is not None:
        if encrypted_secrets:
            try:
                secrets = secret_box.decrypt(encrypted_secrets)
            except SecretBoxError:
                logger.warning("Capture %s: stored secrets could not be decrypted", capture_id)
        if encrypted_overrides:
            try:
                overrides = secret_box.decrypt(encrypted_overrides)
            except SecretBoxError:
                logger.warning("Capture %s: replay header values could not be decrypted", capture_id)

    try:
        relay_security.check_destination_resolved(
            destination,
            allow_private=settings.relay_allow_private_destinations,
            resolver=resolver or socket.getaddrinfo,
        )
        headers = [
            # Stored values were decoded as latin-1 (the HTTP standard), so
            # encoding them the same way restores the exact original bytes.
            # httpx would otherwise refuse any non-ASCII text.
            (name.encode("latin-1", "replace"), value.encode("latin-1", "replace"))
            for name, value in build_forward_headers(
                stored_headers,
                secrets,
                overrides,
                hooklens_headers=[
                    ("x-hooklens-event-id", str(capture_id)),
                    ("x-hooklens-delivery-id", delivery_id),
                    ("x-hooklens-attempt", str(job_attempt)),
                ],
            )
        ]

        # follow_redirects=False: a 301/302 is reported, never followed. Following
        # would let the destination send HookLens (and the secrets in `headers`)
        # to a different address that was never checked.
        # The default transport is the SSRF-safe one: it resolves the host
        # once, checks every address and connects to the checked address, so DNS
        # rebinding cannot swap in an internal one (see safe_transport.py).
        # Tests pass a mock transport instead and never touch the network.
        with httpx.Client(
            transport=transport
            or SafeHTTPTransport(
                allow_private=settings.relay_allow_private_destinations,
                resolver=resolver or socket.getaddrinfo,
            ),
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,  # ignore HTTP(S)_PROXY and similar settings
        ) as client:
            with client.stream(
                method, destination, content=body or None, headers=headers
            ) as response:
                raw, truncated = _read_limited(response)
                preview = make_preview(
                    raw,
                    truncated=truncated,
                    content_encoding=response.headers.get("content-encoding"),
                )
                status_code = response.status_code
    except relay_security.DestinationNotAllowedError as exc:
        return _failure(retry_policy.FAILURE_BLOCKED, str(exc), started)
    except relay_security.DestinationUnresolvedError as exc:
        return _failure(retry_policy.FAILURE_UNRESOLVED, str(exc), started)
    except Exception as exc:
        kind, message = _describe_failure(exc, timeout)
        return _failure(kind, message, started)

    if 200 <= status_code < 300:
        return AttemptOutcome(
            success=True,
            failure_kind=None,
            status_code=status_code,
            preview=preview,
            error=None,
            duration_ms=int((time.perf_counter() - started) * 1000),
        )
    if 300 <= status_code < 400:
        error = f"The destination answered with a redirect (HTTP {status_code}). Redirects are not followed."
    else:
        error = f"The destination answered with HTTP {status_code}."
    return _failure(
        retry_policy.FAILURE_HTTP, error, started, status_code=status_code, preview=preview
    )


def _read_limited(response: httpx.Response) -> tuple[bytes, bool]:
    """Read at most RESPONSE_PREVIEW_BYTES of the reply, then stop.

    The rest of a large (or endless) reply is never downloaded; closing the
    stream discards it. Returns (bytes, was_cut_short).
    """
    if response.is_stream_consumed:
        # Already in memory (some transports, such as test doubles, hand over a
        # complete reply). Cutting it is all that is left to do.
        content = response.content
        return content[:RESPONSE_PREVIEW_BYTES], len(content) > RESPONSE_PREVIEW_BYTES
    collected = bytearray()
    for chunk in response.iter_raw():
        collected.extend(chunk)
        if len(collected) > RESPONSE_PREVIEW_BYTES:
            return bytes(collected[:RESPONSE_PREVIEW_BYTES]), True
    return bytes(collected), False


# --------------------------------------------------------------------------
# Reading (used by the API)
# --------------------------------------------------------------------------


def _require_capture(session: Session, hook_id: int, capture_id: int) -> None:
    """404 unless the capture exists AND belongs to this hook."""
    if not capture_repository.exists_for_hook(session, hook_id, capture_id):
        capture_service.require_hook(session, hook_id)
        raise capture_service.CaptureNotFoundError(capture_id)


def list_attempts(session: Session, hook_id: int, capture_id: int) -> list[DeliveryAttemptRead]:
    """Every attempt of a capture (initial deliveries, retries and replays), oldest first."""
    _require_capture(session, hook_id, capture_id)
    return [
        DeliveryAttemptRead.model_validate(attempt)
        for attempt in delivery_repository.list_for_capture(session, capture_id)
    ]


def list_jobs(session: Session, hook_id: int, capture_id: int) -> list[DeliveryJobRead]:
    """The delivery jobs of a capture, each with its own attempts, oldest first."""
    _require_capture(session, hook_id, capture_id)
    jobs = job_repository.list_for_capture(session, capture_id)
    attempts = delivery_repository.list_for_captures_jobs(session, [job.id for job in jobs])
    result = []
    for job in jobs:
        read = DeliveryJobRead.model_validate(job)
        read.attempts = [DeliveryAttemptRead.model_validate(a) for a in attempts[job.id]]
        result.append(read)
    return result
