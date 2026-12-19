from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Integer, text
from sqlmodel import Field, SQLModel

from app.core.time import utc_now


class EmailVerificationToken(SQLModel, table=True):
    """A single-use 4-digit code emailed to prove that a person owns an address.
    Only a keyed hash of the code is stored (the code itself is in the email).
    The table keeps its old name from the time when a link was emailed instead."""

    __tablename__ = "email_verification_tokens"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(
        sa_column=Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    token_hash: str = Field(max_length=64, unique=True, index=True)  # HMAC of "<user id>:<code>"
    created_at: datetime = Field(default_factory=utc_now, sa_column=Column(DateTime(timezone=True), nullable=False))
    expires_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    used_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True), nullable=True))
    # Wrong (and right) guesses made against this code; see verification_service.
    attempts: int = Field(default=0, sa_column=Column(Integer, nullable=False, server_default=text("0")))
