"""Automatic deletion of old captures (data retention).

What is deleted, and only this
    A capture (the stored request) whose age is over the retention period of
    its owner, together with the delivery jobs and attempts that belong to it
    (the database removes them through ON DELETE CASCADE). Hooks, users,
    sessions and every other capture are never touched.

Whose period applies
    The owner's own choice (users.retention_days) if they made one, else the
    server default RETENTION_DAYS. 0 / unset means "keep forever", so with the
    defaults nothing is ever deleted. A capture of a hook that has no owner
    (created before accounts existed) follows the server default.

What is protected
    A capture is kept while ANY of its delivery jobs is still pending (waiting
    or scheduled for a retry) or being processed, and also while any of its jobs
    was touched inside the retention window (for example a replay made
    yesterday of a year-old request). Delivery history therefore never outlives
    or is cut shorter than the period: it goes together with its capture, and
    only after the last delivery activity is itself older than the period.

How it runs safely
    * Small batches, one short transaction each, so the delivery queue is never blocked.
    * Rows are locked FOR UPDATE SKIP LOCKED: a capture that is being replayed
      or retried at that moment is skipped, not waited for.
    * An advisory lock plus a "last run" check make sure only one worker runs a
      cleanup per interval, however many workers exist.
    * Every pass is recorded in retention_runs (counts only), and runs older
      than 90 days are removed there.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, exists, func, literal_column, select, text
from sqlmodel import Session

from app.core.config import Settings
from app.core.time import utc_now
from app.models.capture import Capture
from app.models.delivery_attempt import DeliveryAttempt
from app.models.delivery_job import DeliveryJob, DeliveryJobStatus
from app.models.hook import Hook
from app.models.retention_run import RetentionRun
from app.models.user import User

logger = logging.getLogger("hooklens.retention")

ADVISORY_LOCK_KEY = 7_203_911_001  # any constant; only the retention job uses it
RUN_HISTORY_DAYS = 90
ONE_DAY = literal_column("interval '1 day'")


@dataclass
class Totals:
    captures: int = 0
    attempts: int = 0
    jobs: int = 0


def user_policy(user: User, settings: Settings) -> int | None:
    """Days this user's captures are kept, or None for "forever"."""
    days = user.retention_days if user.retention_days is not None else settings.retention_days
    return days or None


def _days_expr(settings: Settings):
    """The retention period of the capture's owner, in SQL (NULL = keep forever)."""
    return func.coalesce(User.retention_days, settings.retention_days or None)


def _old_captures(settings: Settings, now: datetime):
    """Select captures older than their owner's period (ids only), joined to the owner."""
    days = _days_expr(settings)
    cutoff = now - days * ONE_DAY
    return (
        select(Capture.id)
        .join(Hook, Hook.id == Capture.hook_id)
        .outerjoin(User, User.id == Hook.user_id)
        .where(days.is_not(None), Capture.received_at < cutoff),
        cutoff,
    )


def _unfinished_or_recent_job(cutoff):
    return exists().where(
        DeliveryJob.capture_id == Capture.id,
        (DeliveryJob.status.in_([DeliveryJobStatus.PENDING, DeliveryJobStatus.PROCESSING]))
        | (DeliveryJob.updated_at >= cutoff),
    )


def count_protected(session: Session, settings: Settings, now: datetime) -> int:
    """Old enough to delete but kept because of an unfinished or recent delivery."""
    base, cutoff = _old_captures(settings, now)
    statement = select(func.count()).select_from(base.where(_unfinished_or_recent_job(cutoff)).subquery())
    return session.execute(statement).scalar_one()


def delete_one_batch(session: Session, settings: Settings, now: datetime) -> Totals:
    """Delete up to RETENTION_BATCH_SIZE eligible captures in the session's transaction."""
    base, cutoff = _old_captures(settings, now)
    ids = (
        session.execute(
            base.where(~_unfinished_or_recent_job(cutoff))
            .order_by(Capture.received_at, Capture.id)
            .limit(settings.retention_batch_size)
            .with_for_update(of=Capture, skip_locked=True)
        )
        .scalars()
        .all()
    )
    if not ids:
        return Totals()
    attempts = session.execute(
        select(func.count()).select_from(DeliveryAttempt).where(DeliveryAttempt.capture_id.in_(ids))
    ).scalar_one()
    jobs = session.execute(
        select(func.count()).select_from(DeliveryJob).where(DeliveryJob.capture_id.in_(ids))
    ).scalar_one()
    session.execute(delete(Capture).where(Capture.id.in_(ids)))
    return Totals(captures=len(ids), attempts=attempts, jobs=jobs)


def _anyone_has_a_policy(session: Session, settings: Settings) -> bool:
    if settings.retention_days:
        return True
    return session.execute(select(exists().where(User.retention_days.is_not(None)))).scalar_one()


def run_if_due(
    session_factory: Callable[[], Session], settings: Settings, now: Callable[[], datetime] = utc_now
) -> RetentionRun | None:
    """Run a cleanup if none ran during the last RETENTION_INTERVAL_MINUTES.

    Returns the recorded run, or None when nothing was due (or another worker
    is running it, or nobody has any retention policy).
    """
    started = now()
    interval = timedelta(minutes=settings.retention_interval_minutes)
    with session_factory() as session:
        # Held until this short transaction ends: two workers cannot both pass the check below.
        if not session.execute(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": ADVISORY_LOCK_KEY}).scalar():
            return None
        last = session.execute(select(func.max(RetentionRun.started_at))).scalar_one()
        if last is not None and started - last < interval:
            return None
        if not _anyone_has_a_policy(session, settings):
            return None
        run = RetentionRun(started_at=started, status="running")
        session.add(run)
        session.commit()
        run_id = run.id

    return _run(session_factory, settings, now, run_id, started)


def _run(
    session_factory: Callable[[], Session],
    settings: Settings,
    now: Callable[[], datetime],
    run_id: int,
    started: datetime,
) -> RetentionRun:
    totals = Totals()
    skipped = 0
    status = "ok"
    error: str | None = None
    try:
        for _ in range(settings.retention_max_batches):
            with session_factory() as session:
                batch = delete_one_batch(session, settings, now())
                session.commit()
            if batch.captures == 0:
                break
            totals.captures += batch.captures
            totals.attempts += batch.attempts
            totals.jobs += batch.jobs
        with session_factory() as session:
            skipped = count_protected(session, settings, now())
    except Exception as exc:  # recorded, then the worker carries on with deliveries
        status = "error"
        error = type(exc).__name__  # the class only: a message can contain data
        logger.error("Retention cleanup failed (%s)", error)

    finished = now()
    with session_factory() as session:
        run = session.get(RetentionRun, run_id)
        run.finished_at = finished
        run.status = status
        run.captures_deleted = totals.captures
        run.attempts_deleted = totals.attempts
        run.jobs_deleted = totals.jobs
        run.skipped_unfinished = skipped
        run.duration_ms = int((finished - started).total_seconds() * 1000)
        run.error = error
        session.add(run)
        session.execute(
            delete(RetentionRun).where(RetentionRun.started_at < finished - timedelta(days=RUN_HISTORY_DAYS))
        )
        session.commit()
        session.refresh(run)
    logger.info(
        "Retention cleanup %s: %d captures deleted (%d attempts, %d jobs went with them), "
        "%d kept because a delivery is unfinished or recent, %d ms",
        status, totals.captures, totals.attempts, totals.jobs, skipped, run.duration_ms,
    )
    return run
