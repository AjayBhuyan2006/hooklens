from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Integer, text
from sqlmodel import Field, SQLModel

from app.core.time import utc_now


class PasswordResetCode(SQLModel, table=True):
    """A single-use 6-digit code emailed so that someone who forgot their password
    can choose a new one. Only a keyed hash of the code is stored. It has its own
    table (not the email-verification one) so the two kinds of code can never be
    mixed up or replace each other."""

    __tablename__ = "password_reset_codes"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(
        sa_column=Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    code_hash: str = Field(max_length=64, unique=True, index=True)  # HMAC of "reset:<user id>:<code>"
    created_at: datetime = Field(default_factory=utc_now, sa_column=Column(DateTime(timezone=True), nullable=False))
    expires_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    used_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True), nullable=True))
    # Guesses made against this code; see password_reset_service.
    attempts: int = Field(default=0, sa_column=Column(Integer, nullable=False, server_default=text("0")))
