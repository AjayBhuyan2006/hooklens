import ipaddress
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Body, Depends, Query, Response, status
from fastapi.exceptions import RequestValidationError
from pydantic import StringConstraints

from app.core.http import TOTAL_COUNT_HEADER
from app.repositories.capture_repository import DELIVERY_STATUSES, CaptureFilters
from app.routers.dependencies import (
    API_ROUTER_DEPENDENCIES,
    CaptureId,
    CurrentUser,
    HookId,
    OwnedHook,
    SecretBoxDep,
    SessionDep,
    SettingsDep,
)
from app.schemas.capture import CaptureDetail, CaptureSummary, CurlExportRead, RecentCapture
from app.schemas.delivery import DeliveryAttemptRead, DeliveryJobRead
from app.schemas.replay import ReplayPreview, ReplayRequest
from app.services import capture_service, delivery_service, rate_limiter, replay_service

router = APIRouter(prefix="/api", tags=["captures"], dependencies=API_ROUTER_DEPENDENCIES)

Skip = Annotated[int, Query(ge=0)]
Limit = Annotated[int, Query(ge=1, le=100)]


@router.get("/hooks/{hook_id}/captures", response_model=list[CaptureSummary])
def list_hook_captures(
    hook_id: HookId,
    _hook: OwnedHook,
    response: Response,
    session: SessionDep,
    skip: Skip = 0,
    limit: Limit = 50,
) -> list[CaptureSummary]:
    """Requests received by one hook, newest first. Total is in X-Total-Count."""
    captures, total = capture_service.list_hook_captures(session, hook_id, skip, limit)
    response.headers[TOTAL_COUNT_HEADER] = str(total)
    return captures


@router.get("/hooks/{hook_id}/captures/{capture_id}", response_model=CaptureDetail)
def get_hook_capture(
    hook_id: HookId, capture_id: CaptureId, session: SessionDep, _hook: OwnedHook
) -> CaptureDetail:
    """One request in full. 404 if it does not belong to this hook."""
    return capture_service.get_hook_capture(session, hook_id, capture_id)


@router.get("/hooks/{hook_id}/captures/{capture_id}/curl", response_model=CurlExportRead)
def export_capture_curl(
    hook_id: HookId,
    capture_id: CaptureId,
    session: SessionDep,
    settings: SettingsDep,
    _hook: OwnedHook,
    style: Literal["bash", "powershell"] = "bash",
) -> CurlExportRead:
    """The request as a cURL command (`style`: bash or powershell).

    Redacted headers are never included (only listed by name), binary or oversized
    bodies are left out, and every omission is explained in `notes`.
    """
    return capture_service.export_curl(session, hook_id, capture_id, settings.public_base_url, style)


@router.get(
    "/hooks/{hook_id}/captures/{capture_id}/deliveries",
    response_model=list[DeliveryAttemptRead],
)
def list_capture_deliveries(
    hook_id: HookId, capture_id: CaptureId, session: SessionDep, _hook: OwnedHook
) -> list[DeliveryAttemptRead]:
    """The relay history of one request, oldest attempt first.

    An empty list means nothing was relayed (the hook had no relay URL).
    404 if the capture does not belong to this hook.
    """
    return delivery_service.list_attempts(session, hook_id, capture_id)


@router.get(
    "/hooks/{hook_id}/captures/{capture_id}/jobs",
    response_model=list[DeliveryJobRead],
)
def list_capture_jobs(
    hook_id: HookId, capture_id: CaptureId, session: SessionDep, _hook: OwnedHook
) -> list[DeliveryJobRead]:
    """The delivery jobs of one request, oldest first, each with its attempts.

    A job is one delivery (the automatic one, or a replay). Its attempts are the
    individual tries, including automatic retries. An empty list means the
    request was never queued for delivery (the hook had no relay URL).
    """
    return delivery_service.list_jobs(session, hook_id, capture_id)


@router.get(
    "/hooks/{hook_id}/captures/{capture_id}/replay",
    response_model=ReplayPreview,
)
def preview_replay(
    hook_id: HookId,
    capture_id: CaptureId,
    _hook: OwnedHook,
    session: SessionDep,
    settings: SettingsDep,
    secret_box: SecretBoxDep,
) -> ReplayPreview:
    """What replaying this request would do, without sending anything.

    Reports whether a replay is possible, where it would go, and which
    sensitive headers can (or cannot) be sent again. Header values are never
    returned, only their names.
    """
    return replay_service.preview(
        session, hook_id, capture_id, settings=settings, secret_box=secret_box
    )


@router.post(
    "/hooks/{hook_id}/captures/{capture_id}/replay",
    response_model=DeliveryJobRead,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        409: {"description": "Hook inactive, no relay URL, or a delivery is still waiting or running"},
        422: {"description": "A header override is not acceptable"},
    },
)
def replay_capture(
    hook_id: HookId,
    capture_id: CaptureId,
    _hook: OwnedHook,
    user: CurrentUser,
    session: SessionDep,
    settings: SettingsDep,
    secret_box: SecretBoxDep,
    payload: Annotated[ReplayRequest | None, Body()] = None,
) -> DeliveryJobRead:
    """Queue a replay: send a saved request to the hook's relay URL again.

    Returns 202 with the new delivery job (status "pending"). The API sends
    nothing itself: the worker process picks the job up, sends the request
    and retries temporary failures. Poll GET .../jobs to follow it. The
    original sender is not contacted and no new capture is created.

    The destination may process the event twice. HookLens cannot know whether
    that is safe.
    """
    rate_limiter.enforce(session, settings, "replay", str(user.id))
    overrides = replay_service.validate_overrides(payload.header_overrides if payload else {})
    return replay_service.queue_replay(
        session,
        hook_id,
        capture_id,
        settings=settings,
        secret_box=secret_box,
        overrides=overrides or None,
    )


Method = Annotated[str, StringConstraints(pattern=r"^[A-Za-z]{1,10}$")]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
EventText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


def _aware(value: datetime | None) -> datetime | None:
    """A date without a time zone is read as UTC (the dashboard always sends one)."""
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _bad(field: str, message: str) -> RequestValidationError:
    return RequestValidationError([{"type": "value_error", "loc": ("query", field), "msg": message, "input": None}])


def parse_filters(
    hook_id: Annotated[int | None, Query(ge=1, le=2_147_483_647)] = None,
    method: Annotated[list[Method] | None, Query(description="Repeat for several methods")] = None,
    path: ShortText | None = None,
    ip: Annotated[str | None, Query(max_length=45)] = None,
    content_type: Annotated[str | None, Query(max_length=255)] = None,
    event: EventText | None = None,
    delivery_status: Literal["none", "pending", "retrying", "processing", "success", "failed"] | None = None,
    response_status: Annotated[int | None, Query(ge=100, le=599)] = None,
    received_from: datetime | None = None,
    received_to: datetime | None = None,
    sort: Literal["received_desc", "received_asc"] = "received_desc",
) -> CaptureFilters:
    """Turns the query string into checked filters. Anything invalid is a 422."""
    assert delivery_status is None or delivery_status in DELIVERY_STATUSES
    if ip is not None:
        try:
            ip = str(ipaddress.ip_address(ip.strip()))
        except ValueError:
            raise _bad("ip", "Not a valid IPv4 or IPv6 address.") from None
    received_from, received_to = _aware(received_from), _aware(received_to)
    if received_from and received_to and received_from > received_to:
        raise _bad("received_from", "The start of the date range is after its end.")
    media_type = content_type.split(";", 1)[0].strip().lower() if content_type else None
    return CaptureFilters(
        hook_id=hook_id,
        methods=tuple(sorted({m.upper() for m in method})) if method else (),
        path_contains=path,
        ip_address=ip,
        content_type=media_type or None,
        event_name=event,
        delivery_status=delivery_status,
        response_status=response_status,
        received_from=received_from,
        received_to=received_to,
        newest_first=sort == "received_desc",
    )


@router.get("/captures", response_model=list[RecentCapture])
def list_recent_captures(
    response: Response,
    session: SessionDep,
    user: CurrentUser,
    filters: Annotated[CaptureFilters, Depends(parse_filters)],
    skip: Skip = 0,
    limit: Limit = 50,
) -> list[RecentCapture]:
    """Search the signed-in user's captured requests (the Requests page).

    Without filters: the newest requests across all of the user's hooks. Every
    filter is optional and they are combined with AND; the search, sorting and
    paging run in the database and the total number of matches is in the
    X-Total-Count header.

    * `method` (repeatable), `path` (contains, any case), `ip` (exact),
      `content_type` (media type, for example application/json), `event` (exact)
    * `delivery_status`: where the request's newest delivery stands
      (`none` = it was never queued for delivery)
    * `response_status`: the destination answered this status code in any attempt
    * `received_from` / `received_to` (ISO 8601; no zone = UTC), `hook_id`
    * `sort`: `received_desc` (default) or `received_asc`
    """
    captures, total = capture_service.list_recent_captures(session, user.id, skip, limit, filters)
    response.headers[TOTAL_COUNT_HEADER] = str(total)
    return captures
