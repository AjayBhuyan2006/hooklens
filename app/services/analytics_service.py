"""Dashboard statistics: real numbers from PostgreSQL aggregations."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlmodel import Session

from app.core.problem import ApiProblem
from app.core.time import utc_now
from app.repositories import analytics_repository as repo
from app.repositories import hook_repository, job_repository
from app.schemas.analytics import (
    AnalyticsOverview,
    AnalyticsRange,
    DeliveryTotals,
    FailedDelivery,
    MethodShare,
    TopHook,
    VolumePoint,
)
from app.services.hook_service import HookNotFoundError

DEFAULT_DAYS = 7
MAX_RANGE = timedelta(days=366)
HOURLY_UP_TO = timedelta(hours=48)
TOP_HOOKS = 5
RECENT_FAILURES = 10
PREVIEW_LENGTH = 200


def resolve_timezone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise ApiProblem(422, "Unknown time zone.", "bad_timezone") from None


def _bucket_starts(start: datetime, end: datetime, unit: str, zone: ZoneInfo) -> list[datetime]:
    """Every bucket between start and end as naive local times, so that empty
    hours and days appear in the chart as zero instead of being skipped."""
    step = timedelta(hours=1) if unit == "hour" else timedelta(days=1)
    first = start.astimezone(zone).replace(tzinfo=None)
    first = first.replace(minute=0, second=0, microsecond=0)
    if unit == "day":
        first = first.replace(hour=0)
    last = (end - timedelta(microseconds=1)).astimezone(zone).replace(tzinfo=None)
    points = []
    current = first
    while current <= last:
        points.append(current)
        current += step
    return points


def overview(
    session: Session,
    *,
    user_id: int,
    start: datetime | None,
    end: datetime | None,
    hook_id: int | None,
    timezone_name: str,
) -> AnalyticsOverview:
    zone = resolve_timezone(timezone_name)
    end = end or utc_now()
    start = start or end - timedelta(days=DEFAULT_DAYS)
    if start >= end:
        raise ApiProblem(422, "The start of the date range must be before its end.", "bad_range")
    if end - start > MAX_RANGE:
        raise ApiProblem(422, "The date range can be at most 366 days.", "range_too_long")
    if hook_id is not None and hook_repository.get_for_user(session, hook_id, user_id) is None:
        raise HookNotFoundError(hook_id)  # somebody else's hook looks like a missing one

    unit = "hour" if end - start <= HOURLY_UP_TO else "day"
    hooks_total, hooks_active = repo.hook_totals(session, user_id)
    counts = repo.delivery_counts(session, user_id, start, end, hook_id)
    finished = counts["completed"] + counts["failed"]

    found = repo.volume(session, user_id, start, end, hook_id, unit=unit, tz=zone.key)
    volume = [
        VolumePoint(bucket=point.isoformat(timespec="seconds"), count=found.get(point, 0))
        for point in _bucket_starts(start, end, unit, zone)
    ]

    failed_rows = repo.recent_failed_jobs(session, user_id, start, end, hook_id, RECENT_FAILURES)
    last = job_repository.last_attempts(session, [row[0].id for row in failed_rows])
    failures = []
    for job, row_hook_id, hook_name, method in failed_rows:
        attempt = last.get(job.id)
        error = (attempt.error_message or attempt.response_preview) if attempt else None
        failures.append(
            FailedDelivery(
                job_id=job.id,
                capture_id=job.capture_id,
                hook_id=row_hook_id,
                hook_name=hook_name,
                method=method,
                failed_at=job.completed_at or job.updated_at,
                attempts=job.current_attempt,
                last_response_status_code=attempt.response_status_code if attempt else None,
                last_error=(error[:PREVIEW_LENGTH] if error else None),
            )
        )

    return AnalyticsOverview(
        range=AnalyticsRange(start=start, end=end, bucket=unit, timezone=zone.key),
        total_hooks=hooks_total,
        active_hooks=hooks_active,
        total_captures=repo.capture_total(session, user_id, start, end, hook_id),
        deliveries=DeliveryTotals(
            completed=counts["completed"],
            failed=counts["failed"],
            pending=counts["open"],
            success_rate=round(counts["completed"] / finished, 4) if finished else None,
        ),
        volume=volume,
        top_hooks=[TopHook(hook_id=i, name=n, count=c) for i, n, c in repo.top_hooks(session, user_id, start, end, hook_id, TOP_HOOKS)],
        methods=[MethodShare(method=m, count=c) for m, c in repo.methods(session, user_id, start, end, hook_id)],
        recent_failures=failures,
    )
