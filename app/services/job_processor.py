"""The heart of the worker: claim a job, send it, record the result.

One call of process_next_job() does this, in three separate database
transactions with the slow network call in between:

  1. CLAIM    (transaction 1)  lock one due job, mark it "processing", note who
                               holds it and since when (the lease), and create
                               the DeliveryAttempt row for this try.
  2. SEND     (no transaction) the HTTP request. No database connection or row
                               lock is held while waiting for the destination.
  3. FINISH   (transaction 2)  save the outcome on the attempt and move the job
                               on: completed, scheduled for a retry, or failed.

Why not one transaction for everything? A lock held for the length of an HTTP
request (up to the timeout) would tie up a database connection, and a worker
that dies would simply roll everything back, losing the fact that a request was
perhaps sent. With the lease, a crash leaves a visible trace ("processing",
locked_at) that the next worker can recognise and recover.

Guarantee: AT LEAST ONCE. See the README ("Delivery guarantees").
"""

import logging
import random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

import httpx
from sqlmodel import Session

from app.core.config import Settings
from app.core.secret_box import SecretBox
from app.core.time import utc_now
from app.models.delivery_attempt import DeliveryAttempt, DeliveryKind, DeliveryStatus
from app.models.delivery_job import DeliveryJob, DeliveryJobStatus, DeliveryJobType
from app.repositories import delivery_repository, job_repository
from app.services import delivery_service, relay_security, retry_policy

# Why each attempt exists, derived from the job that made it.
_KIND_OF_JOB_TYPE = {
    DeliveryJobType.INITIAL_DELIVERY: DeliveryKind.INITIAL,
    DeliveryJobType.REPLAY: DeliveryKind.REPLAY,
    DeliveryJobType.MANUAL_RETRY: DeliveryKind.MANUAL_RETRY,
}

logger = logging.getLogger(__name__)

LEASE_EXPIRED_MESSAGE = (
    "The worker stopped before this attempt finished (its lease expired). "
    "The destination may or may not have received the request."
)

SessionFactory = Callable[[], Session]


@dataclass(frozen=True)
class ClaimedJob:
    """What the sending step needs, as plain data (no database objects)."""

    job_id: int
    attempt_id: int
    capture_id: int
    destination_url: str
    delivery_id: str
    job_attempt: int
    max_attempts: int
    encrypted_overrides: str | None


def _close_job(job: DeliveryJob, status: DeliveryJobStatus, now: datetime) -> None:
    """Move a job to a final state and drop everything it no longer needs."""
    job.status = status
    job.completed_at = now
    job.locked_at = None
    job.lock_owner = None
    job.encrypted_overrides = None  # typed header values must not linger
    job.updated_at = now


def claim_next_job(
    session: Session, *, owner: str, now: datetime, settings: Settings
) -> tuple[bool, ClaimedJob | None]:
    """Transaction 1. Returns (did_something, claimed_job).

    (False, None)  nothing is due.
    (True, None)   a job was found but needed no sending: its lease had expired
                   and it had no tries left, so it was closed as failed.
    (True, job)    the job is claimed; send it.
    """
    job = job_repository.claim_candidate(
        session, now=now, lock_timeout_seconds=settings.delivery_job_lock_timeout
    )
    if job is None:
        return False, None
    assert job.id is not None

    if job.status == DeliveryJobStatus.PROCESSING:
        # Lease expired: the previous worker died (or hung) mid-attempt.
        abandoned = delivery_repository.latest_processing_for_job(session, job.id)
        if abandoned is not None:
            abandoned.status = DeliveryStatus.FAILED
            abandoned.error_message = LEASE_EXPIRED_MESSAGE
            abandoned.completed_at = now
        logger.warning(
            "Job %s: lease of %s expired (try %s of %s); recovering it",
            job.id, job.lock_owner, job.current_attempt, job.max_attempts,
            extra={"job_id": job.id, "capture_id": job.capture_id, "attempt": job.current_attempt},
        )
        if job.current_attempt >= job.max_attempts:
            # Counted like any other failed try. Without this, a delivery that
            # crashes every worker that touches it would be retried forever.
            _close_job(job, DeliveryJobStatus.FAILED, now)
            session.commit()
            return True, None

    job.status = DeliveryJobStatus.PROCESSING
    job.locked_at = now
    job.lock_owner = owner
    job.current_attempt += 1
    job.updated_at = now

    attempt = DeliveryAttempt(
        capture_id=job.capture_id,
        job_id=job.id,
        job_attempt=job.current_attempt,
        attempt_number=delivery_repository.next_attempt_number(session, job.capture_id),
        kind=_KIND_OF_JOB_TYPE[job.job_type],
        status=DeliveryStatus.PROCESSING,
        destination_url=job.destination_url,
        attempted_at=now,
        started_at=now,
    )
    session.add(attempt)
    session.flush()
    claimed = ClaimedJob(
        job_id=job.id,
        attempt_id=attempt.id,  # type: ignore[arg-type]
        capture_id=job.capture_id,
        destination_url=job.destination_url,
        delivery_id=str(job.delivery_id),
        job_attempt=job.current_attempt,
        max_attempts=job.max_attempts,
        encrypted_overrides=job.encrypted_overrides,
    )
    session.commit()
    return True, claimed


def finish_attempt(
    session: Session,
    claimed: ClaimedJob,
    outcome: delivery_service.AttemptOutcome,
    *,
    owner: str,
    now: datetime,
    settings: Settings,
    rng: Callable[[], float] = random.random,
) -> str:
    """Transaction 2. Record the outcome and decide what happens to the job.

    Returns a short word for logging and tests: "completed", "retry",
    "failed" or "lease_lost".
    """
    job = job_repository.get_locked(session, claimed.job_id)
    attempt = delivery_repository.get(session, claimed.attempt_id)

    # The attempt row always gets the truth about what happened, even if the
    # lease was lost meanwhile: the request WAS sent.
    if attempt is not None:
        attempt.status = DeliveryStatus.SUCCESS if outcome.success else DeliveryStatus.FAILED
        attempt.response_status_code = outcome.status_code
        attempt.response_preview = outcome.preview
        attempt.error_message = outcome.error
        attempt.completed_at = now
        attempt.duration_ms = outcome.duration_ms

    if job is None:  # the capture (and so the job) was deleted meanwhile
        session.commit()
        return "failed"

    holds_lease = (
        job.status == DeliveryJobStatus.PROCESSING
        and job.lock_owner == owner
        and job.current_attempt == claimed.job_attempt
    )
    if not holds_lease:
        # Our lease expired and another worker took the job over. The new
        # owner decides what happens next; touching the job now would corrupt it.
        session.commit()
        logger.warning(
            "Job %s: finished after losing its lease; job state left to its new owner", job.id,
            extra={"job_id": job.id, "capture_id": claimed.capture_id, "delivery_id": claimed.delivery_id},
        )
        return "lease_lost"

    job.updated_at = now
    if outcome.success:
        _close_job(job, DeliveryJobStatus.COMPLETED, now)
        result = "completed"
    elif (
        retry_policy.is_retryable(outcome.failure_kind or "", outcome.status_code, settings)
        and job.current_attempt < job.max_attempts
    ):
        delay = retry_policy.retry_delay_seconds(job.current_attempt, settings, rng)
        job.status = DeliveryJobStatus.PENDING
        job.next_attempt_at = now + timedelta(seconds=delay)
        job.locked_at = None
        job.lock_owner = None
        result = "retry"
    else:
        _close_job(job, DeliveryJobStatus.FAILED, now)
        result = "failed"
    session.commit()
    logger.info(
        "Job %s try %s of %s: %s",
        claimed.job_id, claimed.job_attempt, claimed.max_attempts,
        {"completed": "delivered", "retry": "failed, retry scheduled", "failed": "failed permanently"}[result],
        extra={
            "job_id": claimed.job_id, "capture_id": claimed.capture_id, "delivery_id": claimed.delivery_id,
            "attempt": claimed.job_attempt, "max_attempts": claimed.max_attempts, "outcome": result,
            "status_code": outcome.status_code, "duration_ms": outcome.duration_ms,
        },
    )
    return result


def process_next_job(
    session_factory: SessionFactory,
    *,
    settings: Settings,
    secret_box: SecretBox | None,
    owner: str,
    now: Callable[[], datetime] = utc_now,
    transport: httpx.BaseTransport | None = None,
    resolver: relay_security.Resolver | None = None,
    rng: Callable[[], float] = random.random,
) -> bool:
    """Claim and process at most one job. Returns False when nothing was due.

    `now`, `transport`, `resolver` and `rng` exist so tests can control time,
    the network and the retry jitter.
    """
    with session_factory() as session:
        did_something, claimed = claim_next_job(session, owner=owner, now=now(), settings=settings)
    if claimed is None:
        return did_something

    outcome = delivery_service.send_attempt(
        session_factory,
        capture_id=claimed.capture_id,
        destination_url=claimed.destination_url,
        delivery_id=claimed.delivery_id,
        job_attempt=claimed.job_attempt,
        encrypted_overrides=claimed.encrypted_overrides,
        settings=settings,
        secret_box=secret_box,
        transport=transport,
        resolver=resolver,
    )
    with session_factory() as session:
        finish_attempt(session, claimed, outcome, owner=owner, now=now(), settings=settings, rng=rng)
    return True
