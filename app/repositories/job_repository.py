"""Database queries for delivery jobs. No business rules live here."""

from collections.abc import Sequence
from datetime import datetime, timedelta

from sqlalchemy import and_, or_
from sqlmodel import Session, func, select

from app.models.capture import Capture
from app.models.delivery_attempt import DeliveryAttempt
from app.models.delivery_job import DeliveryJob, DeliveryJobStatus
from app.models.hook import Hook


def get(session: Session, job_id: int) -> DeliveryJob | None:
    return session.get(DeliveryJob, job_id)


def get_locked(session: Session, job_id: int) -> DeliveryJob | None:
    """The job with its row locked until the transaction ends."""
    statement = select(DeliveryJob).where(DeliveryJob.id == job_id).with_for_update()
    return session.exec(statement).first()


def get_for_user_locked(session: Session, job_id: int, user_id: int) -> tuple[DeliveryJob, Capture] | None:
    """The job and its capture, with the CAPTURE row locked, but only if the job
    belongs to one of this user's hooks. Locking the capture (like a replay does)
    makes two simultaneous retries take turns."""
    statement = (
        select(DeliveryJob, Capture)
        .join(Capture, Capture.id == DeliveryJob.capture_id)
        .join(Hook, Hook.id == Capture.hook_id)
        .where(DeliveryJob.id == job_id, Hook.user_id == user_id)
        .with_for_update(of=Capture)
    )
    row = session.exec(statement).first()
    return None if row is None else (row[0], row[1])


def last_attempts(session: Session, job_ids: Sequence[int]) -> dict[int, DeliveryAttempt]:
    """The newest attempt of each given job (one query). Jobs not tried yet are absent."""
    if not job_ids:
        return {}
    statement = (
        select(DeliveryAttempt)
        .where(DeliveryAttempt.job_id.in_(job_ids))
        .order_by(DeliveryAttempt.job_id, DeliveryAttempt.id)
    )
    return {attempt.job_id: attempt for attempt in session.exec(statement).all()}


def newest_job_ids(session: Session, capture_ids: Sequence[int]) -> dict[int, int]:
    """{capture_id: id of its newest job} (one query)."""
    if not capture_ids:
        return {}
    statement = (
        select(DeliveryJob.capture_id, func.max(DeliveryJob.id))
        .where(DeliveryJob.capture_id.in_(capture_ids))
        .group_by(DeliveryJob.capture_id)
    )
    return {capture_id: job_id for capture_id, job_id in session.exec(statement).all()}


def claim_candidate(
    session: Session, *, now: datetime, lock_timeout_seconds: float
) -> DeliveryJob | None:
    """Lock and return ONE job that a worker may work on, or None.

    A job is available when it is
      * "pending" and due (next_attempt_at has passed), or
      * "processing" but its lease ran out (locked_at is older than the lock
        timeout): the worker that held it is assumed to have died.

    FOR UPDATE SKIP LOCKED is what makes several workers safe: each worker's
    query silently skips rows another worker has locked in its own open
    transaction, so two workers can never receive the same job, and nobody
    waits for anybody else.
    """
    stale_before = now - timedelta(seconds=lock_timeout_seconds)
    statement = (
        select(DeliveryJob)
        .where(
            or_(
                and_(
                    DeliveryJob.status == DeliveryJobStatus.PENDING,
                    DeliveryJob.next_attempt_at <= now,
                ),
                and_(
                    DeliveryJob.status == DeliveryJobStatus.PROCESSING,
                    DeliveryJob.locked_at < stale_before,
                ),
            )
        )
        .order_by(DeliveryJob.next_attempt_at, DeliveryJob.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    return session.exec(statement).first()


def list_for_capture(session: Session, capture_id: int) -> Sequence[DeliveryJob]:
    """Every job of one capture, oldest first."""
    statement = (
        select(DeliveryJob)
        .where(DeliveryJob.capture_id == capture_id)
        .order_by(DeliveryJob.id)
    )
    return session.exec(statement).all()


def latest_for_capture(session: Session, capture_id: int) -> DeliveryJob | None:
    statement = (
        select(DeliveryJob)
        .where(DeliveryJob.capture_id == capture_id)
        .order_by(DeliveryJob.id.desc())
        .limit(1)
    )
    return session.exec(statement).first()


def latest_state_by_capture(
    session: Session, capture_ids: Sequence[int]
) -> dict[int, tuple[DeliveryJobStatus, int]]:
    """(status, current_attempt) of the newest job of each given capture.

    One query for the whole page. Captures without a job are absent.
    """
    if not capture_ids:
        return {}
    statement = (
        select(DeliveryJob.capture_id, DeliveryJob.status, DeliveryJob.current_attempt)
        .where(DeliveryJob.capture_id.in_(capture_ids))
        .order_by(DeliveryJob.capture_id, DeliveryJob.id)
    )
    # Oldest -> newest per capture, so the last row written wins.
    return {cid: (status, attempt) for cid, status, attempt in session.exec(statement).all()}


# ---- the overview list (all jobs, newest first) ---------------------------

_STATE_FILTERS = {
    "pending": and_(DeliveryJob.status == DeliveryJobStatus.PENDING, DeliveryJob.current_attempt == 0),
    "retrying": and_(DeliveryJob.status == DeliveryJobStatus.PENDING, DeliveryJob.current_attempt > 0),
    "processing": DeliveryJob.status == DeliveryJobStatus.PROCESSING,
    "completed": DeliveryJob.status == DeliveryJobStatus.COMPLETED,
    "failed": DeliveryJob.status == DeliveryJobStatus.FAILED,
}
STATES = tuple(_STATE_FILTERS)


def list_overview(
    session: Session, *, user_id: int, state: str | None, hook_id: int | None, skip: int, limit: int
) -> tuple[list[tuple], int]:
    """(rows, total) for ONE user's hooks. Each row: (job, hook_id, hook_name, method).

    Only the needed capture columns are read, never the body.
    """
    base = (
        select(DeliveryJob, Capture.hook_id, Hook.name, Capture.method)
        .join(Capture, Capture.id == DeliveryJob.capture_id)
        .join(Hook, Hook.id == Capture.hook_id)
        .where(Hook.user_id == user_id)
    )
    count = (
        select(func.count())
        .select_from(DeliveryJob)
        .join(Capture, Capture.id == DeliveryJob.capture_id)
        .join(Hook, Hook.id == Capture.hook_id)
        .where(Hook.user_id == user_id)
    )
    if state is not None:
        base = base.where(_STATE_FILTERS[state])
        count = count.where(_STATE_FILTERS[state])
    if hook_id is not None:
        base = base.where(Capture.hook_id == hook_id)
        count = count.where(Capture.hook_id == hook_id)
    rows = session.exec(base.order_by(DeliveryJob.id.desc()).offset(skip).limit(limit)).all()
    return [tuple(row) for row in rows], session.exec(count).one()


def count_by_state(session: Session, *, user_id: int, hook_id: int | None) -> dict[str, int]:
    counts: dict[str, int] = {}
    for state, condition in _STATE_FILTERS.items():
        statement = (
            select(func.count())
            .select_from(DeliveryJob)
            .join(Capture, Capture.id == DeliveryJob.capture_id)
            .join(Hook, Hook.id == Capture.hook_id)
            .where(condition, Hook.user_id == user_id)
        )
        if hook_id is not None:
            statement = statement.where(Capture.hook_id == hook_id)
        counts[state] = session.exec(statement).one()
    return counts
