"""Manual replay: send a saved request to the hook's relay URL again.

A replay does NOT contact the original sender (Stripe, GitHub, ...) and does
NOT create a new Capture. It creates a new DeliveryJob (type "replay") for the
existing capture. Nothing is sent by the API: the worker process picks the job
up and sends it with the same code as the first delivery, retrying temporary
failures like any other job.

What is sent again:
* the method, the raw body bytes and the query parameters, exactly as stored;
* the stored headers, minus hop-by-hop / Host / Content-Length (see
  delivery_service). Sensitive headers are sent only if HookLens kept them
  encrypted when the request arrived (Phase 5 does that for hooks that had a
  relay URL and a RELAY_SECRET_KEY). Otherwise the original value is gone for
  good and is reported as "unavailable" instead of being faked;
* header overrides typed by the person for this replay only. They are saved
  on the job ENCRYPTED (so a retry by another process still has them) and
  removed as soon as the job is completed or failed. This needs RELAY_SECRET_KEY.

The destination is the hook's relay URL as it is TODAY, not the one used for
the original delivery. Each attempt records the address it really used.
"""

import re

from sqlmodel import Session

from app.core.config import Settings
from app.core.secret_box import SecretBox, SecretBoxError
from app.models.capture import Capture
from app.models.delivery_job import DeliveryJobStatus, DeliveryJobType
from app.models.hook import Hook
from app.repositories import capture_repository, hook_repository, job_repository
from app.schemas.delivery import DeliveryJobRead
from app.schemas.replay import ReplayPreview
from app.services import delivery_service, job_service, relay_security
from app.services.capture_service import (
    REDACTED_VALUE,
    CaptureNotFoundError,
    is_sensitive_header,
)
from app.services.hook_service import HookNotFoundError

MAX_OVERRIDES = 20
MAX_OVERRIDE_NAME_LENGTH = 100
MAX_OVERRIDE_VALUE_LENGTH = 4096

# RFC 9110 "token": the characters allowed in a header name.
_HEADER_NAME = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")
# Printable ASCII and tab. No CR/LF (header injection), no NUL, no other controls.
_HEADER_VALUE = re.compile(r"^[\t\x20-\x7e]+$")


class ReplayNotAllowedError(Exception):
    """A replay cannot be started right now. `code` is machine readable and
    `message` is safe to show to the person."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class InvalidOverrideError(Exception):
    """A header override is not acceptable. Never contains the value itself."""

    def __init__(self, header: str, message: str) -> None:
        super().__init__(message)
        self.header = header
        self.message = message


# --------------------------------------------------------------------------
# Header overrides
# --------------------------------------------------------------------------


def validate_overrides(raw: dict[str, str]) -> dict[str, str]:
    """Check header overrides and return them with lower-case names.

    Only headers that are normally forwarded can be overridden: Host,
    Content-Length and hop-by-hop headers describe the connection and are
    always rebuilt by HookLens.
    """
    if len(raw) > MAX_OVERRIDES:
        raise InvalidOverrideError("", f"At most {MAX_OVERRIDES} headers can be overridden.")
    cleaned: dict[str, str] = {}
    for name, value in raw.items():
        lowered = name.strip().lower()
        if not lowered or len(lowered) > MAX_OVERRIDE_NAME_LENGTH or not _HEADER_NAME.match(lowered):
            raise InvalidOverrideError(name[:MAX_OVERRIDE_NAME_LENGTH], "Not a valid header name.")
        if lowered in delivery_service.DO_NOT_FORWARD_HEADERS or lowered.startswith(
            delivery_service.HOOKLENS_HEADER_PREFIX
        ):
            raise InvalidOverrideError(lowered, "This header is set by HookLens and cannot be overridden.")
        if lowered in cleaned:
            raise InvalidOverrideError(lowered, "This header was given more than once.")
        if not value or len(value) > MAX_OVERRIDE_VALUE_LENGTH or not _HEADER_VALUE.match(value):
            raise InvalidOverrideError(
                lowered,
                f"The value must be 1-{MAX_OVERRIDE_VALUE_LENGTH} printable ASCII characters.",
            )
        cleaned[lowered] = value
    return cleaned


# --------------------------------------------------------------------------
# Looking at a capture before replaying it
# --------------------------------------------------------------------------


def _load(session: Session, hook_id: int, capture_id: int, *, lock: bool = False) -> tuple[Hook, Capture]:
    """The hook and capture, or 404. A capture of ANOTHER hook is 'not found'
    too, so one hook's request can never be replayed through a different hook."""
    hook = hook_repository.get_by_id(session, hook_id)
    if hook is None:
        raise HookNotFoundError(hook_id)
    finder = capture_repository.get_for_hook_locked if lock else capture_repository.get_for_hook
    capture = finder(session, hook_id, capture_id)
    if capture is None:
        raise CaptureNotFoundError(capture_id)
    return hook, capture


def _blocked_reason(hook: Hook, settings: Settings) -> tuple[str, str] | None:
    """(code, message) when the hook cannot be replayed through, else None."""
    if not hook.is_active:
        return "hook_inactive", "This hook is inactive. Activate it to replay requests."
    if not hook.relay_url:
        return "no_relay_url", "This hook has no relay URL. Add one to replay requests."
    try:
        # The relay URL may have been saved before the rules existed, or the
        # settings may have changed since. (The host name is checked again,
        # after DNS, when the attempt runs.)
        relay_security.check_destination_shape(
            hook.relay_url, allow_private=settings.relay_allow_private_destinations
        )
    except relay_security.DestinationNotAllowedError as exc:
        return "destination_not_allowed", f"The relay URL is not allowed: {exc}"
    return None


# Used by the manual retry of a failed delivery, which has the same preconditions.
blocked_reason = _blocked_reason


def _sensitive_header_names(capture: Capture, secret_box: SecretBox | None) -> tuple[list[str], list[str]]:
    """(held, unavailable) names of the sensitive headers the original request had."""
    redacted = sorted(
        name
        for name, value in capture.headers.items()
        if value == REDACTED_VALUE
        and is_sensitive_header(name)
        and name not in delivery_service.DO_NOT_FORWARD_HEADERS
    )
    held_names: set[str] = set()
    if capture.relay_secrets and secret_box is not None:
        try:
            held_names = set(secret_box.decrypt(capture.relay_secrets))
        except SecretBoxError:
            held_names = set()  # wrong or rotated key: the secrets are unreadable
    held = [name for name in redacted if name in held_names]
    unavailable = [name for name in redacted if name not in held_names]
    return held, unavailable


def preview(
    session: Session,
    hook_id: int,
    capture_id: int,
    *,
    settings: Settings,
    secret_box: SecretBox | None,
) -> ReplayPreview:
    """Describe what replaying this capture would do (the dashboard's dialog)."""
    hook, capture = _load(session, hook_id, capture_id)
    blocked = _blocked_reason(hook, settings)
    held, unavailable = _sensitive_header_names(capture, secret_box)
    return ReplayPreview(
        can_replay=blocked is None,
        blocked_reason=blocked[1] if blocked else None,
        destination_url=hook.relay_url,
        method=capture.method,
        stored_secret_headers=held,
        unavailable_headers=unavailable,
        can_override_headers=secret_box is not None,
    )


# --------------------------------------------------------------------------
# Starting a replay
# --------------------------------------------------------------------------


def queue_replay(
    session: Session,
    hook_id: int,
    capture_id: int,
    *,
    settings: Settings,
    secret_box: SecretBox | None,
    overrides: dict[str, str] | None = None,
) -> DeliveryJobRead:
    """Create a pending "replay" job for a capture and return it.

    Nothing is sent here; the worker does that. `overrides` must already be
    checked by validate_overrides().
    """
    encrypted_overrides = None
    if overrides:
        if secret_box is None:
            # The values have to be stored (encrypted) so that a retry by a
            # different process can still use them. No key, no safe place.
            raise InvalidOverrideError(
                "",
                "Header values for a replay need RELAY_SECRET_KEY to be set, because the "
                "replay is queued in the database and the values must be stored encrypted.",
            )
        encrypted_overrides = secret_box.encrypt(overrides)

    hook, capture = _load(session, hook_id, capture_id, lock=True)
    blocked = _blocked_reason(hook, settings)
    if blocked is not None:
        session.rollback()  # release the row lock
        raise ReplayNotAllowedError(*blocked)

    latest = job_repository.latest_for_capture(session, capture_id)
    if latest is not None and latest.status in (
        DeliveryJobStatus.PENDING,
        DeliveryJobStatus.PROCESSING,
    ):
        session.rollback()
        raise ReplayNotAllowedError(
            "delivery_in_progress",
            "This request still has a delivery waiting or in progress "
            "(including scheduled retries). Wait for it to finish before replaying.",
        )

    relay_url = hook.relay_url
    assert relay_url is not None  # guaranteed by _blocked_reason
    job = job_service.new_job(
        capture_id=capture_id,
        destination_url=relay_url,
        job_type=DeliveryJobType.REPLAY,
        max_attempts=settings.delivery_max_attempts,
        encrypted_overrides=encrypted_overrides,
    )
    session.add(job)
    session.commit()  # also releases the row lock
    session.refresh(job)
    return DeliveryJobRead.model_validate(job)
