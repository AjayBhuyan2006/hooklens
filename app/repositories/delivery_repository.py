"""Database queries for delivery attempts. No business rules live here."""

from collections.abc import Sequence

from sqlmodel import Session, func, select

from app.models.delivery_attempt import DeliveryAttempt


def get(session: Session, attempt_id: int) -> DeliveryAttempt | None:
    return session.get(DeliveryAttempt, attempt_id)


def next_attempt_number(session: Session, capture_id: int) -> int:
    """The next capture-wide number (initial try, retries and replays share one count)."""
    statement = select(func.max(DeliveryAttempt.attempt_number)).where(
        DeliveryAttempt.capture_id == capture_id
    )
    return (session.exec(statement).one() or 0) + 1


def list_for_capture(session: Session, capture_id: int) -> Sequence[DeliveryAttempt]:
    """The full history of one capture, oldest attempt first."""
    statement = (
        select(DeliveryAttempt)
        .where(DeliveryAttempt.capture_id == capture_id)
        .order_by(DeliveryAttempt.attempt_number)
    )
    return session.exec(statement).all()


def list_for_captures_jobs(
    session: Session, job_ids: Sequence[int]
) -> dict[int, list[DeliveryAttempt]]:
    """Attempts grouped by job id (one query), oldest first."""
    grouped: dict[int, list[DeliveryAttempt]] = {job_id: [] for job_id in job_ids}
    if not job_ids:
        return grouped
    statement = (
        select(DeliveryAttempt)
        .where(DeliveryAttempt.job_id.in_(job_ids))
        .order_by(DeliveryAttempt.job_id, DeliveryAttempt.job_attempt)
    )
    for attempt in session.exec(statement).all():
        grouped[attempt.job_id].append(attempt)
    return grouped


def latest_processing_for_job(session: Session, job_id: int) -> DeliveryAttempt | None:
    """The attempt a (possibly dead) worker left in the "processing" state."""
    statement = (
        select(DeliveryAttempt)
        .where(DeliveryAttempt.job_id == job_id, DeliveryAttempt.status == "processing")
        .order_by(DeliveryAttempt.job_attempt.desc())
        .limit(1)
    )
    return session.exec(statement).first()
