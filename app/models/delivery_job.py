import enum
import uuid
from datetime import datetime

from sqlalchemy import Column, DateTime, Enum, Index, String, Text, Uuid, text
from sqlmodel import Field, SQLModel

from app.core.time import utc_now


class DeliveryJobType(str, enum.Enum):
    INITIAL_DELIVERY = "initial_delivery"  # created when a request is captured
    REPLAY = "replay"  # created when a person presses Replay
    MANUAL_RETRY = "manual_retry"  # created when a person retries a permanently failed delivery


class DeliveryJobStatus(str, enum.Enum):
    PENDING = "pending"  # waiting for a worker (first try, or a scheduled retry)
    PROCESSING = "processing"  # a worker has claimed it and is sending
    COMPLETED = "completed"  # the destination answered 2xx
    FAILED = "failed"  # gave up: permanent error or no tries left


def _enum_column(enum_cls: type[enum.Enum], name: str, length: int) -> Column:
    # VARCHAR instead of a PostgreSQL ENUM type, like the other status columns:
    # adding a value later needs no ALTER TYPE.
    return Column(
        Enum(
            enum_cls,
            name=name,
            native_enum=False,
            length=length,
            values_callable=lambda cls: [member.value for member in cls],
        ),
        nullable=False,
    )


class DeliveryJob(SQLModel, table=True):
    """One piece of delivery work: "send this capture to this URL, retrying
    temporary failures". This is the job QUEUE; it lives in PostgreSQL so it
    survives restarts and can be shared by several worker processes.

    The job only holds the STATE of the work (how many tries so far, when the
    next one is due, who is working on it). Every real HTTP try is a separate
    DeliveryAttempt row, so history and state stay apart.
    """

    __tablename__ = "delivery_jobs"
    __table_args__ = (
        # "Which jobs are due?" is the question every worker asks every few
        # seconds: pending jobs whose next_attempt_at has passed.
        Index("ix_delivery_jobs_status_next_attempt_at", "status", "next_attempt_at"),
        # "The newest job of this capture" (delivery status of a request, the
        # filters on the Requests page, retention) reads the end of this index.
        Index("ix_delivery_jobs_capture_id_id", "capture_id", "id"),
        # Analytics: jobs created inside a date range.
        Index("ix_delivery_jobs_created_at", "created_at"),
        # Finding jobs whose lease ran out only looks at processing jobs, so
        # the index only contains those (and stays tiny).
        Index(
            "ix_delivery_jobs_processing_locked_at",
            "locked_at",
            postgresql_where=text("status = 'processing'"),
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    # No index=True: ix_delivery_jobs_capture_id_id (below) starts with capture_id and also serves the foreign key.
    capture_id: int = Field(foreign_key="captures.id", ondelete="CASCADE")
    # Sent to the destination as X-HookLens-Delivery-Id. The same for every
    # try of this job, so the destination can recognise a repeated delivery.
    delivery_id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        sa_column=Column(Uuid, nullable=False, unique=True),
    )
    job_type: DeliveryJobType = Field(
        default=DeliveryJobType.INITIAL_DELIVERY,
        sa_column=_enum_column(DeliveryJobType, "delivery_job_type", 30),
    )
    status: DeliveryJobStatus = Field(
        default=DeliveryJobStatus.PENDING,
        sa_column=_enum_column(DeliveryJobStatus, "delivery_job_status", 20),
    )
    # The address this job sends to, fixed when the job was created.
    destination_url: str = Field(sa_column=Column(Text, nullable=False))
    # Tries started so far (0 = none yet) and the most it may make.
    current_attempt: int = Field(default=0, ge=0)
    max_attempts: int = Field(ge=1)
    # When the job is next due. For a new job: now. After a failed try: later.
    next_attempt_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    # The lease: set while a worker holds the job. A worker that dies leaves
    # these behind; once locked_at is older than the lock timeout, another
    # worker may take the job over.
    locked_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    lock_owner: str | None = Field(default=None, sa_column=Column(String(200), nullable=True))
    # Header values typed for a replay, encrypted (Fernet). Needed because a
    # replay may be retried later by another process. Removed as soon as the
    # job is completed or failed.
    encrypted_overrides: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    created_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    updated_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    completed_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
