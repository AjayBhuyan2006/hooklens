from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Integer
from sqlmodel import Field, SQLModel

from app.core.time import utc_now


def _timestamp(nullable: bool = False) -> Column:
    return Column(DateTime(timezone=True), nullable=nullable)


class AuthSession(SQLModel, table=True):
    """One signed-in browser. The login cookie holds a random token; only its
    SHA-256 hash is stored here, so a copy of the database cannot be used to
    sign in.

    expires_at is the IDLE deadline: it moves forward each time the user does
    something (a sliding window). absolute_expires_at never moves, so even a
    user who is active every day must sign in again after SESSION_ABSOLUTE_DAYS.
    """

    __tablename__ = "auth_sessions"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(
        sa_column=Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    token_hash: str = Field(max_length=64, unique=True, index=True)
    created_at: datetime = Field(default_factory=utc_now, sa_column=_timestamp())
    last_seen_at: datetime = Field(default_factory=utc_now, sa_column=_timestamp())
    expires_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False, index=True))
    absolute_expires_at: datetime = Field(sa_column=_timestamp())
    revoked_at: datetime | None = Field(default=None, sa_column=_timestamp(nullable=True))
    user_agent: str | None = Field(default=None, max_length=255)
