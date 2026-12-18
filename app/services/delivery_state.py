"""Turning job rows into the single word shown next to a captured request."""

from collections.abc import Sequence

from sqlmodel import Session

from app.models.delivery_job import DeliveryJobStatus
from app.repositories import job_repository
from app.schemas.delivery import DeliveryState


def delivery_state(status: DeliveryJobStatus, current_attempt: int) -> DeliveryState:
    """A "pending" job that has already been tried is a scheduled RETRY, which
    deserves its own word: it is not waiting for its first try, and it is not
    a permanent failure either."""
    if status == DeliveryJobStatus.PENDING:
        return "retrying" if current_attempt > 0 else "pending"
    if status == DeliveryJobStatus.PROCESSING:
        return "processing"
    if status == DeliveryJobStatus.COMPLETED:
        return "success"
    return "failed"


def states_by_capture(session: Session, capture_ids: Sequence[int]) -> dict[int, DeliveryState]:
    """The state of the newest job of each capture (one query)."""
    return {
        capture_id: delivery_state(status, attempt)
        for capture_id, (status, attempt) in job_repository.latest_state_by_capture(
            session, capture_ids
        ).items()
    }
