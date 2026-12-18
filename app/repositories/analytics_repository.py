"""Aggregation queries for the dashboard statistics.

Everything here is a GROUP BY / COUNT done by PostgreSQL. No capture is ever
loaded into Python, and every query starts from the user's own hooks.
"""

from datetime import datetime

from sqlalchemy import Integer, case, cast, func, literal_column
from sqlmodel import Session, select

from app.models.capture import Capture
from app.models.delivery_job import DeliveryJob, DeliveryJobStatus
from app.models.hook import Hook


def hook_totals(session: Session, user_id: int) -> tuple[int, int]:
    """(all hooks, active hooks). Not limited by the date range: it is "how many hooks do I have"."""
    total, active = session.exec(
        select(func.count(), func.coalesce(func.sum(cast(Hook.is_active, Integer)), 0)).where(
            Hook.user_id == user_id
        )
    ).one()
    return int(total), int(active)


def _captures_in_range(user_id: int, start: datetime, end: datetime, hook_id: int | None):
    conditions = [Hook.user_id == user_id, Capture.received_at >= start, Capture.received_at < end]
    if hook_id is not None:
        conditions.append(Capture.hook_id == hook_id)
    return conditions


def capture_total(session: Session, user_id: int, start: datetime, end: datetime, hook_id: int | None) -> int:
    statement = (
        select(func.count())
        .select_from(Capture)
        .join(Hook, Hook.id == Capture.hook_id)
        .where(*_captures_in_range(user_id, start, end, hook_id))
    )
    return session.exec(statement).one()


def volume(
    session: Session, user_id: int, start: datetime, end: datetime, hook_id: int | None, *, unit: str, tz: str
) -> dict[datetime, int]:
    """{start of the bucket in the user's local time (naive): captures}. `unit` is "hour" or "day"."""
    bucket = func.date_trunc(literal_column(f"'{unit}'"), func.timezone(tz, Capture.received_at)).label("bucket")
    statement = (
        select(bucket, func.count())
        .select_from(Capture)
        .join(Hook, Hook.id == Capture.hook_id)
        .where(*_captures_in_range(user_id, start, end, hook_id))
        .group_by(bucket)
        .order_by(bucket)
    )
    return {row[0]: row[1] for row in session.exec(statement).all()}


def top_hooks(
    session: Session, user_id: int, start: datetime, end: datetime, hook_id: int | None, limit: int
) -> list[tuple[int, str | None, int]]:
    count = func.count().label("n")
    statement = (
        select(Capture.hook_id, Hook.name, count)
        .select_from(Capture)
        .join(Hook, Hook.id == Capture.hook_id)
        .where(*_captures_in_range(user_id, start, end, hook_id))
        .group_by(Capture.hook_id, Hook.name)
        .order_by(count.desc(), Capture.hook_id)
        .limit(limit)
    )
    return [(row[0], row[1], row[2]) for row in session.exec(statement).all()]


def methods(
    session: Session, user_id: int, start: datetime, end: datetime, hook_id: int | None
) -> list[tuple[str, int]]:
    count = func.count().label("n")
    statement = (
        select(Capture.method, count)
        .select_from(Capture)
        .join(Hook, Hook.id == Capture.hook_id)
        .where(*_captures_in_range(user_id, start, end, hook_id))
        .group_by(Capture.method)
        .order_by(count.desc(), Capture.method)
    )
    return [(row[0], row[1]) for row in session.exec(statement).all()]


def _jobs_in_range(user_id: int, start: datetime, end: datetime, hook_id: int | None):
    conditions = [Hook.user_id == user_id, DeliveryJob.created_at >= start, DeliveryJob.created_at < end]
    if hook_id is not None:
        conditions.append(Capture.hook_id == hook_id)
    return conditions


def delivery_counts(
    session: Session, user_id: int, start: datetime, end: datetime, hook_id: int | None
) -> dict[str, int]:
    """Jobs created in the range by outcome: completed, failed, and open (pending,
    retrying or processing: not finished yet)."""
    statement = (
        select(
            func.coalesce(func.sum(case((DeliveryJob.status == DeliveryJobStatus.COMPLETED, 1), else_=0)), 0),
            func.coalesce(func.sum(case((DeliveryJob.status == DeliveryJobStatus.FAILED, 1), else_=0)), 0),
            func.coalesce(
                func.sum(
                    case(
                        (DeliveryJob.status.in_([DeliveryJobStatus.PENDING, DeliveryJobStatus.PROCESSING]), 1),
                        else_=0,
                    )
                ),
                0,
            ),
        )
        .select_from(DeliveryJob)
        .join(Capture, Capture.id == DeliveryJob.capture_id)
        .join(Hook, Hook.id == Capture.hook_id)
        .where(*_jobs_in_range(user_id, start, end, hook_id))
    )
    completed, failed, open_ = session.exec(statement).one()
    return {"completed": int(completed), "failed": int(failed), "open": int(open_)}


def recent_failed_jobs(
    session: Session, user_id: int, start: datetime, end: datetime, hook_id: int | None, limit: int
) -> list[tuple]:
    """(job, hook_id, hook_name, method) of the newest permanently failed jobs,
    by the time they gave up (inside the range)."""
    gave_up = func.coalesce(DeliveryJob.completed_at, DeliveryJob.updated_at)
    conditions = [
        Hook.user_id == user_id,
        DeliveryJob.status == DeliveryJobStatus.FAILED,
        gave_up >= start,
        gave_up < end,
    ]
    if hook_id is not None:
        conditions.append(Capture.hook_id == hook_id)
    statement = (
        select(DeliveryJob, Capture.hook_id, Hook.name, Capture.method)
        .join(Capture, Capture.id == DeliveryJob.capture_id)
        .join(Hook, Hook.id == Capture.hook_id)
        .where(*conditions)
        .order_by(gave_up.desc(), DeliveryJob.id.desc())
        .limit(limit)
    )
    return [tuple(row) for row in session.exec(statement).all()]
