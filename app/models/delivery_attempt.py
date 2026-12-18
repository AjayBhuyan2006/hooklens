import enum
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Column, DateTime, Enum, Text, UniqueConstraint
from sqlmodel import Field, Relationship, SQLModel

from app.core.time import utc_now

if TYPE_CHECKING:
    from app.models.capture import Capture


class DeliveryStatus(str, enum.Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    SUCCESS = "success"
    FAILED = "failed"


class DeliveryKind(str, enum.Enum):
    """Why an attempt exists."""

    INITIAL = "initial"  # the automatic delivery when the request first arrived
    REPLAY = "replay"  # a person pressed Replay in the dashboard
    MANUAL_RETRY = "manual_retry"  # a person retried a permanently failed delivery


class DeliveryAttempt(SQLModel, table=True):
    """One try at forwarding a capture to the hook's relay_url.

    Since Phase 7 every attempt belongs to a DeliveryJob (job_id), and a job
    makes one attempt per try (job_attempt 1, 2, ...). A worker creates the row
    when it STARTS the try, so the history is never rewritten: a retry adds a
    new row. attempt_number counts attempts of the whole capture (initial
    delivery, its retries and replays) in order.

    Life cycle: processing (the HTTP request is running) -> success (the
    destination answered 2xx) or failed (anything else). "pending" exists for
    rows created before Phase 7.
    """

    __tablename__ = "delivery_attempts"
    __table_args__ = (
        UniqueConstraint("capture_id", "attempt_number", name="uq_delivery_capture_attempt"),
        UniqueConstraint("job_id", "job_attempt", name="uq_delivery_job_attempt"),
    )

    id: int | None = Field(default=None, primary_key=True)
    capture_id: int = Field(foreign_key="captures.id", ondelete="CASCADE", index=True)
    attempt_number: int = Field(ge=1)
    job_id: int = Field(foreign_key="delivery_jobs.id", ondelete="CASCADE", index=True)
    # 1 for the first try of the job, 2 for the first retry, ...
    job_attempt: int = Field(default=1, ge=1)
    # "initial" or "replay". Stored as VARCHAR for the same reason as status.
    kind: DeliveryKind = Field(
        default=DeliveryKind.INITIAL,
        sa_column=Column(
            Enum(
                DeliveryKind,
                name="delivery_kind",
                native_enum=False,
                length=20,
                values_callable=lambda enum_cls: [member.value for member in enum_cls],
            ),
            nullable=False,
        ),
    )
    # native_enum=False stores a VARCHAR instead of a PostgreSQL ENUM type,
    # so adding a status later does not need a painful ALTER TYPE migration.
    status: DeliveryStatus = Field(
        default=DeliveryStatus.PENDING,
        sa_column=Column(
            Enum(
                DeliveryStatus,
                name="delivery_status",
                native_enum=False,
                length=20,
                values_callable=lambda enum_cls: [member.value for member in enum_cls],
            ),
            nullable=False,
            index=True,
        ),
    )
    # The address used for THIS attempt. Copied from the hook when the attempt
    # is created, so editing the hook's relay_url later does not rewrite history.
    destination_url: str = Field(sa_column=Column(Text, nullable=False))
    response_status_code: int | None = Field(default=None)
    # A short, truncated piece of the destination's reply (never the whole body).
    response_preview: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    error_message: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    # When the attempt was created (queued).
    attempted_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    # When the HTTP request actually started, and when it finished.
    started_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    completed_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    duration_ms: int | None = Field(default=None)

    capture: "Capture" = Relationship(back_populates="delivery_attempts")
