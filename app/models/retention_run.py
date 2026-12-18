from datetime import datetime

from sqlalchemy import Column, DateTime, Index, Text
from sqlmodel import Field, SQLModel

from app.core.time import utc_now


class RetentionRun(SQLModel, table=True):
    """One pass of the cleanup job: what it looked at and what it removed.

    This is the cleanup's own audit trail (what was deleted, when, how long it
    took). It never holds any request data, only counts. Rows are small and are
    themselves deleted after 90 days by the same job.
    """

    __tablename__ = "retention_runs"
    __table_args__ = (Index("ix_retention_runs_started_at", "started_at"),)

    id: int | None = Field(default=None, primary_key=True)
    started_at: datetime = Field(
        default_factory=utc_now, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    finished_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    # "ok" or "error". An error keeps only the exception CLASS name in `error`.
    status: str = Field(default="ok", max_length=10)
    captures_deleted: int = Field(default=0)
    # Rows that disappeared WITH those captures (foreign key cascade).
    attempts_deleted: int = Field(default=0)
    jobs_deleted: int = Field(default=0)
    # Old enough to delete, but kept because a delivery is still waiting,
    # running or was touched inside the retention window.
    skipped_unfinished: int = Field(default=0)
    duration_ms: int = Field(default=0)
    error: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
