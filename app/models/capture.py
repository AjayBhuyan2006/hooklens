from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import Column, DateTime, Index, LargeBinary, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, Relationship, SQLModel

from app.core.time import utc_now

if TYPE_CHECKING:
    from app.models.delivery_attempt import DeliveryAttempt
    from app.models.hook import Hook


class Capture(SQLModel, table=True):
    """One HTTP request received by a hook."""

    __tablename__ = "captures"
    # Supports the main dashboard query: "latest captures for this hook".
    # Its leftmost column (hook_id) also serves plain hook_id lookups and the FK.
    __table_args__ = (
        Index("ix_captures_hook_id_received_at", "hook_id", "received_at"),
        # Newest-first across hooks (the Requests page) and "everything older
        # than the cutoff" (retention) both walk this one in order.
        Index("ix_captures_received_at_id", "received_at", "id"),
    )

    id: int | None = Field(default=None, primary_key=True)
    hook_id: int = Field(foreign_key="hooks.id", ondelete="CASCADE")
    method: str = Field(max_length=10)
    path: str = Field(max_length=2048)
    headers: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False),
    )
    query_params: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False),
    )
    # Raw bytes (PostgreSQL bytea), so any payload (JSON, form data, binary)
    # is stored exactly as received. Nothing is decoded or re-encoded on the
    # way in; deciding how to display it (text, hex, base64) happens on read.
    body: bytes = Field(
        default=b"",
        sa_column=Column(LargeBinary, nullable=False),
    )
    # Size of `body` in bytes, so lists can show it without loading the body.
    body_size: int = Field(default=0)
    # Encrypted JSON of the sensitive headers (Authorization, ...) so the relay
    # can forward them. NEVER returned by any API or schema. Only written when
    # the hook has a relay URL and RELAY_SECRET_KEY is set. See core/secret_box.py.
    relay_secrets: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    ip_address: str | None = Field(default=None, max_length=45)  # fits IPv6
    # The media type of the body, lower-case and without parameters
    # ("application/json", not "Application/JSON; charset=utf-8"). Kept next to
    # the raw headers so the Requests page can filter on it with an index-friendly
    # equality instead of parsing JSON for every row. NULL when the request had no
    # Content-Type header.
    content_type: str | None = Field(default=None, max_length=255)
    # The event the sender says this is ("push", "payment_intent.succeeded"),
    # when it can be read reliably: from a well-known header or a top-level field
    # of a JSON body. NULL otherwise. See services/event_extraction.py.
    event_name: str | None = Field(default=None, max_length=100)
    received_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )

    hook: "Hook" = Relationship(back_populates="captures")
    delivery_attempts: list["DeliveryAttempt"] = Relationship(
        back_populates="capture",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )
