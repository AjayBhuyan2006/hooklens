import secrets
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, false
from sqlmodel import Field, Relationship, SQLModel

from app.core.time import utc_now

if TYPE_CHECKING:
    from app.models.capture import Capture


def generate_token() -> str:
    """Generate a URL-safe, cryptographically secure token (~43 characters)."""
    return secrets.token_urlsafe(32)


class Hook(SQLModel, table=True):
    """A unique webhook endpoint. One hook receives many captures."""

    __tablename__ = "hooks"

    id: int | None = Field(default=None, primary_key=True)
    token: str = Field(
        default_factory=generate_token,
        max_length=64,
        unique=True,
        index=True,
    )
    name: str | None = Field(default=None, max_length=100)
    relay_url: str | None = Field(default=None, max_length=2048)
    is_active: bool = Field(default=True)
    # The owner. NULL only for hooks that existed before Phase 8 and have not
    # been claimed yet (python -m app.claim_legacy_hooks). Such hooks still
    # capture webhooks, but no user can see or change them.
    user_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
        ),
    )
    # HMAC signing secret, encrypted with the application key (never returned
    # by the API). signature_required switches verification on for this hook.
    signing_secret_encrypted: str | None = Field(default=None)
    signature_required: bool = Field(
        default=False,
        sa_column=Column(Boolean, nullable=False, server_default=false()),
    )
    created_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )

    captures: list["Capture"] = Relationship(
        back_populates="hook",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )
