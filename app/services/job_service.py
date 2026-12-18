"""Creating delivery jobs and reading them for the API.

Creating a job is deliberately tiny: it only builds a row. The caller saves it
in its own transaction (a new request: together with the capture), and a
separate worker process does the sending (job_processor.py).
"""

from datetime import datetime

from sqlmodel import Session

from app.core.config import Settings
from app.core.problem import ApiProblem
from app.core.time import utc_now
from app.models.delivery_job import DeliveryJob, DeliveryJobStatus, DeliveryJobType
from app.repositories import hook_repository, job_repository
from app.schemas.delivery import DeliveryCounts, DeliveryJobRead, DeliveryJobSummary

PREVIEW_LENGTH = 200


class UnknownStateError(ValueError):
    pass


def new_job(
    *,
    capture_id: int,
    destination_url: str,
    job_type: DeliveryJobType,
    max_attempts: int,
    encrypted_overrides: str | None = None,
    now: datetime | None = None,
) -> DeliveryJob:
    """A pending job that is due immediately (not yet saved)."""
    moment = now or utc_now()
    return DeliveryJob(
        capture_id=capture_id,
        job_type=job_type,
        destination_url=destination_url,
        max_attempts=max_attempts,
        encrypted_overrides=encrypted_overrides,
        next_attempt_at=moment,
        created_at=moment,
        updated_at=moment,
    )


def list_overview(
    session: Session, *, user_id: int, state: str | None, hook_id: int | None, skip: int, limit: int
) -> tuple[list[DeliveryJobSummary], int]:
    if state is not None and state not in job_repository.STATES:
        raise UnknownStateError(state)
    rows, total = job_repository.list_overview(
        session, user_id=user_id, state=state, hook_id=hook_id, skip=skip, limit=limit
    )
    job_ids = [job.id for job, *_ in rows]
    last = job_repository.last_attempts(session, job_ids)
    newest = job_repository.newest_job_ids(session, list({job.capture_id for job, *_ in rows}))
    summaries = [
        DeliveryJobSummary(
            id=job.id,
            capture_id=job.capture_id,
            hook_id=row_hook_id,
            hook_name=hook_name,
            method=method,
            job_type=job.job_type,
            status=job.status,
            current_attempt=job.current_attempt,
            max_attempts=job.max_attempts,
            next_attempt_at=job.next_attempt_at,
            created_at=job.created_at,
            updated_at=job.updated_at,
            completed_at=job.completed_at,
            last_response_status_code=(last[job.id].response_status_code if job.id in last else None),
            last_response_preview=_clip(last[job.id].response_preview) if job.id in last else None,
            last_error=_clip(last[job.id].error_message) if job.id in last else None,
            can_retry=job.status == DeliveryJobStatus.FAILED and newest.get(job.capture_id) == job.id,
        )
        for job, row_hook_id, hook_name, method in rows
    ]
    return summaries, total


def counts(session: Session, *, user_id: int, hook_id: int | None) -> DeliveryCounts:
    return DeliveryCounts(**job_repository.count_by_state(session, user_id=user_id, hook_id=hook_id))


def _clip(text: str | None) -> str | None:
    if text is None:
        return None
    return text if len(text) <= PREVIEW_LENGTH else text[:PREVIEW_LENGTH] + "..."


def retry_failed_job(
    session: Session, *, user_id: int, job_id: int, settings: Settings
) -> DeliveryJobRead:
    """Queue a NEW delivery for the request of a permanently failed job.

    * The old job and all its attempts stay exactly as they are: a retry is a new
      job (type "manual_retry") with its own attempts, so history is never
      overwritten and the attempt numbering of the request just continues.
    * Only a job in state "failed" can be retried, and only if it is still the
      NEWEST job of its request. A second click, a second tab or a replay made in
      the meantime therefore cannot create a duplicate: they get 409.
    * The same hook rules as a replay apply (active, valid relay URL). The
      destination is the hook's relay URL as it is now.
    * Nothing is sent here; the worker does that, with its usual retries.
    * Somebody else's job is a 404, exactly like one that does not exist.
    """
    found = job_repository.get_for_user_locked(session, job_id, user_id)
    if found is None:
        session.rollback()
        raise ApiProblem(404, "Delivery not found", "job_not_found")
    job, capture = found
    if job.status != DeliveryJobStatus.FAILED:
        session.rollback()
        raise ApiProblem(409, "Only a permanently failed delivery can be retried.", "not_failed")
    newest = job_repository.latest_for_capture(session, capture.id)
    if newest is None or newest.id != job.id:
        session.rollback()
        raise ApiProblem(
            409,
            "This request already has a newer delivery. Open it instead of retrying this one.",
            "superseded",
        )
    hook = hook_repository.get_by_id(session, capture.hook_id)
    from app.services import replay_service  # local import: replay_service imports this module

    blocked = replay_service.blocked_reason(hook, settings) if hook else ("hook_gone", "The hook no longer exists.")
    if blocked is not None:
        session.rollback()
        raise ApiProblem(409, blocked[1], blocked[0])
    new = new_job(
        capture_id=capture.id,
        destination_url=hook.relay_url,
        job_type=DeliveryJobType.MANUAL_RETRY,
        max_attempts=settings.delivery_max_attempts,
    )
    session.add(new)
    session.commit()  # also releases the capture lock
    session.refresh(new)
    return DeliveryJobRead.model_validate(new)
