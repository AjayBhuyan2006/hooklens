import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.models.delivery_attempt import DeliveryKind, DeliveryStatus
from app.models.delivery_job import DeliveryJobStatus, DeliveryJobType

# One word for "where does this request's delivery stand", used in tables.
#   pending     waiting for a worker (no try yet)
#   processing  a worker is sending it now
#   retrying    a try failed; another one is scheduled
#   success     delivered (2xx)
#   failed      gave up (permanent error, or no tries left)
DeliveryState = Literal["pending", "processing", "retrying", "success", "failed"]


class DeliveryAttemptRead(BaseModel):
    """One try at forwarding a capture. Never contains request headers or secrets."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    capture_id: int
    job_id: int
    # Position of this try inside its job (1 = first try, 2 = first retry, ...).
    job_attempt: int
    # Position among ALL attempts of the capture (initial delivery, retries, replays).
    attempt_number: int
    kind: DeliveryKind
    status: DeliveryStatus
    destination_url: str
    response_status_code: int | None
    response_preview: str | None
    error_message: str | None
    attempted_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    duration_ms: int | None


class DeliveryJobRead(BaseModel):
    """A delivery job and its tries. Never exposes the lock owner or any header value."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    capture_id: int
    # Sent to the destination as X-HookLens-Delivery-Id on every try of this job.
    delivery_id: uuid.UUID
    job_type: DeliveryJobType
    status: DeliveryJobStatus
    destination_url: str
    current_attempt: int
    max_attempts: int
    # When the next try is due. Meaningful while the job is "pending".
    next_attempt_at: datetime
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None
    attempts: list[DeliveryAttemptRead] = []


class DeliveryJobSummary(BaseModel):
    """One row of the deliveries overview."""

    id: int
    capture_id: int
    hook_id: int
    hook_name: str | None
    method: str
    job_type: DeliveryJobType
    status: DeliveryJobStatus
    current_attempt: int
    max_attempts: int
    next_attempt_at: datetime
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None
    # What the newest attempt of this job got (null while it has not been tried).
    last_response_status_code: int | None = None
    # First 200 characters of the destination's answer, or of the error, so a
    # failure can be understood without opening the job.
    last_response_preview: str | None = None
    last_error: str | None = None
    # True for a permanently failed job that is also the newest job of its
    # request, i.e. one that "Retry delivery" may be used on.
    can_retry: bool = False


class RetryRequest(BaseModel):
    """Body of POST /api/jobs/{id}/retry. The explicit confirmation stops an
    accidental or scripted call from queueing a delivery by mistake."""

    model_config = ConfigDict(extra="forbid")

    confirm: Literal[True]


class DeliveryCounts(BaseModel):
    pending: int
    retrying: int
    processing: int
    completed: int
    failed: int
