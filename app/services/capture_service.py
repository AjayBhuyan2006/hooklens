"""Business logic for turning an incoming webhook request into a Capture."""

import base64
import logging
from collections.abc import Iterable
from datetime import datetime
from typing import Literal

from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session

from app.core.secret_box import SecretBox
from app.models.capture import Capture
from app.models.delivery_job import DeliveryJobType
from app.models.hook import Hook
from app.repositories import capture_repository, hook_repository
from app.schemas.capture import CaptureDetail, CaptureSummary, CurlExportRead, RecentCapture
from app.schemas.delivery import DeliveryState
from app.services import curl_export, delivery_state, event_extraction, job_service
from app.services.hook_service import HookNotFoundError

logger = logging.getLogger(__name__)

REDACTED_VALUE = "[REDACTED]"

# Headers whose values are credentials. The name is kept, the value is not.
SENSITIVE_HEADER_NAMES = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "x-api-key",
        "api-key",
        "x-auth-token",
        "x-access-token",
        "x-csrf-token",
        "x-xsrf-token",
    }
)
# Any header whose name contains one of these is treated as sensitive too,
# which catches custom names such as "X-My-App-Secret".
SENSITIVE_HEADER_FRAGMENTS = ("token", "secret", "password", "api-key", "apikey")

# Column limits from the Capture model.
MAX_METHOD_LENGTH = 10
MAX_PATH_LENGTH = 2048
MAX_IP_LENGTH = 45


class CaptureStorageError(Exception):
    """Raised when a capture could not be written to the database."""


class CaptureNotFoundError(Exception):
    """Raised when a capture does not exist, or belongs to a different hook."""


def _json_safe(text: str) -> str:
    """Make a string storable in PostgreSQL JSONB.

    JSONB cannot hold the NUL character, and a request such as "?a=%00"
    would otherwise crash the insert. It is replaced by a visible escape.
    """
    return text.replace("\x00", "\\x00")


def is_sensitive_header(name: str) -> bool:
    lowered = name.lower()
    return lowered in SENSITIVE_HEADER_NAMES or any(
        fragment in lowered for fragment in SENSITIVE_HEADER_FRAGMENTS
    )


def redact_headers(raw_headers: Iterable[tuple[str, str]]) -> dict[str, str]:
    """Turn raw header pairs into a JSON-friendly dict with secrets removed.

    - Names are lower-cased (HTTP header names are case-insensitive).
    - A header sent more than once is joined with ", " (RFC 9110).
    - Sensitive values are replaced by "[REDACTED]". The original value is
      never stored anywhere.
    """
    grouped: dict[str, list[str]] = {}
    for name, value in raw_headers:
        grouped.setdefault(_json_safe(name.lower()), []).append(value)

    return {
        name: REDACTED_VALUE if is_sensitive_header(name) else _json_safe(", ".join(values))
        for name, values in grouped.items()
    }


def extract_sensitive_headers(raw_headers: Iterable[tuple[str, str]]) -> dict[str, str]:
    """The real values of the sensitive headers, keyed like redact_headers() keys them."""
    grouped: dict[str, list[str]] = {}
    for name, value in raw_headers:
        if is_sensitive_header(name):
            grouped.setdefault(_json_safe(name.lower()), []).append(value)
    return {name: ", ".join(values) for name, values in grouped.items()}


def normalize_query_params(pairs: Iterable[tuple[str, str]]) -> dict[str, list[str]]:
    """Turn query pairs into {name: [values]}.

    Every value is a list, even when the parameter appears once, so repeated
    parameters ("?tag=a&tag=b") are kept and readers handle one shape only.
    """
    grouped: dict[str, list[str]] = {}
    for key, value in pairs:
        grouped.setdefault(_json_safe(key), []).append(_json_safe(value))
    return grouped


def capture_request(
    session: Session,
    hook: Hook,
    *,
    method: str,
    path: str,
    headers: Iterable[tuple[str, str]],
    query_params: Iterable[tuple[str, str]],
    body: bytes,
    ip_address: str | None,
    received_at: datetime,
    secret_box: SecretBox | None = None,
    relay_url: str | None = None,
    max_attempts: int = 5,
) -> int:
    """Store one received request and return the new capture id.

    If `relay_url` is given, a pending delivery job for it is saved in the SAME
    transaction as the capture: either both exist or neither does. A job can
    therefore never point at a capture that failed to save, and a saved
    capture with a relay URL can never be left without its job. A separate
    worker process picks the job up later.

    Pass `secret_box` ONLY when the request will be relayed. The sensitive
    headers are then also stored encrypted (never in plain text), so the relay
    can forward them. Everything readable through the API stays redacted.

    Raises CaptureStorageError if the database write fails. The error is
    logged WITHOUT the request data, tokens or SQL parameters.
    """
    hook_id = hook.id
    header_pairs = list(headers)
    relay_secrets = None
    if secret_box is not None:
        secret_values = extract_sensitive_headers(header_pairs)
        if secret_values:
            relay_secrets = secret_box.encrypt(secret_values)
    stored_headers = redact_headers(header_pairs)
    content_type = event_extraction.normalize_content_type(stored_headers.get("content-type"))
    capture = Capture(
        hook_id=hook_id,
        method=method.upper()[:MAX_METHOD_LENGTH],
        path=_json_safe(path)[:MAX_PATH_LENGTH],
        headers=stored_headers,
        content_type=content_type,
        event_name=event_extraction.extract_event_name(stored_headers, content_type, body),
        query_params=normalize_query_params(query_params),
        body=body,
        body_size=len(body),
        relay_secrets=relay_secrets,
        ip_address=ip_address[:MAX_IP_LENGTH] if ip_address else None,
        received_at=received_at,
    )
    try:
        return capture_repository.save(
            session,
            capture,
            job_factory=(
                (
                    lambda capture_id: job_service.new_job(
                        capture_id=capture_id,
                        destination_url=relay_url,
                        job_type=DeliveryJobType.INITIAL_DELIVERY,
                        max_attempts=max_attempts,
                    )
                )
                if relay_url
                else None
            ),
        )
    except SQLAlchemyError as exc:
        session.rollback()
        logger.error(
            "Failed to store capture for hook_id=%s (%s)", hook_id, type(exc).__name__
        )
        raise CaptureStorageError("Could not store the capture") from exc


# --------------------------------------------------------------------------
# Reading captures (used by the dashboard)
# --------------------------------------------------------------------------

BodyEncoding = Literal["utf-8", "base64"]


def decode_body(body: bytes) -> tuple[str, BodyEncoding]:
    """Choose how a stored body is sent to the browser.

    Valid UTF-8 text is sent as text. Anything else, including text that
    contains NUL characters (a sign of binary data), is sent as base64 so
    that no byte is lost or changed.
    """
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        return base64.b64encode(body).decode("ascii"), "base64"
    if "\x00" in text:
        return base64.b64encode(body).decode("ascii"), "base64"
    return text, "utf-8"


def to_summary(capture: Capture, delivery_status: DeliveryState | None) -> CaptureSummary:
    return CaptureSummary(**_summary_fields(capture), delivery_status=delivery_status)


def to_recent(
    capture: Capture, hook_name: str | None, delivery_status: DeliveryState | None
) -> RecentCapture:
    return RecentCapture(
        **_summary_fields(capture), delivery_status=delivery_status, hook_name=hook_name
    )


def to_detail(capture: Capture, delivery_status: DeliveryState | None) -> CaptureDetail:
    body, body_encoding = decode_body(capture.body)
    return CaptureDetail(
        **_summary_fields(capture),
        delivery_status=delivery_status,
        headers=capture.headers,
        query_params=capture.query_params,
        body=body,
        body_encoding=body_encoding,
    )


def _summary_fields(capture: Capture) -> dict[str, object]:
    return {
        "id": capture.id,
        "hook_id": capture.hook_id,
        "method": capture.method,
        "path": capture.path,
        "ip_address": capture.ip_address,
        "content_type": capture.headers.get("content-type"),
        "event_name": capture.event_name,
        "body_size": capture.body_size,
        "received_at": capture.received_at,
    }


def require_hook(session: Session, hook_id: int) -> None:
    if hook_repository.get_by_id(session, hook_id) is None:
        raise HookNotFoundError(hook_id)


def list_hook_captures(
    session: Session, hook_id: int, skip: int, limit: int
) -> tuple[list[CaptureSummary], int]:
    """A page of one hook's captures plus the hook's total capture count."""
    require_hook(session, hook_id)
    captures = capture_repository.list_for_hook(session, hook_id, skip=skip, limit=limit)
    total = capture_repository.count_for_hook(session, hook_id)
    statuses = delivery_state.states_by_capture(
        session, [capture.id for capture in captures]
    )
    return [to_summary(capture, statuses.get(capture.id)) for capture in captures], total


def get_hook_capture(session: Session, hook_id: int, capture_id: int) -> CaptureDetail:
    """One capture in full. A capture of another hook counts as not found."""
    require_hook(session, hook_id)
    capture = capture_repository.get_for_hook(session, hook_id, capture_id)
    if capture is None:
        raise CaptureNotFoundError(capture_id)
    statuses = delivery_state.states_by_capture(session, [capture_id])
    return to_detail(capture, statuses.get(capture_id))


def export_curl(
    session: Session, hook_id: int, capture_id: int, public_base_url: str, style: str
) -> CurlExportRead:
    """A cURL command that repeats this captured request (see services/curl_export.py).

    The address is the hook's own URL on this server, so the command sends the
    request to HookLens again; change the address to point it somewhere else.
    """
    require_hook(session, hook_id)
    capture = capture_repository.get_for_hook(session, hook_id, capture_id)
    if capture is None:
        raise CaptureNotFoundError(capture_id)
    exported = curl_export.build_curl(
        method=capture.method,
        url=curl_export.full_url(public_base_url, capture.path, capture.query_params or {}),
        headers=capture.headers or {},
        body=capture.body or b"",
        style=style,
    )
    return CurlExportRead(
        command=exported.command,
        style=exported.style,
        notes=exported.notes,
        redacted_headers=exported.redacted_headers,
        body_included=exported.body_included,
    )


def list_recent_captures(
    session: Session,
    user_id: int,
    skip: int,
    limit: int,
    filters: capture_repository.CaptureFilters | None = None,
) -> tuple[list[RecentCapture], int]:
    """A page of the user's captures that match `filters` (all of them without
    filters), plus the total number of matches. Filtering, sorting and paging
    all happen in PostgreSQL."""
    filters = filters or capture_repository.CaptureFilters()
    rows = capture_repository.search_for_user(session, user_id, filters, skip=skip, limit=limit)
    total = capture_repository.count_for_user_matching(session, user_id, filters)
    statuses = delivery_state.states_by_capture(
        session, [capture.id for capture, _ in rows]
    )
    return [
        to_recent(capture, hook_name, statuses.get(capture.id)) for capture, hook_name in rows
    ], total
