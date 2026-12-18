from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from app.schemas.delivery import DeliveryState


class CaptureResponse(BaseModel):
    """Response sent back to the service that delivered the webhook."""

    message: str = "Webhook captured successfully"
    capture_id: int


class CaptureSummary(BaseModel):
    """One row of a captures table. Never contains headers or the body."""

    id: int
    hook_id: int
    method: str
    path: str
    ip_address: str | None
    content_type: str | None
    # The event the sender named (header or JSON field), when readable reliably.
    event_name: str | None = None
    body_size: int
    received_at: datetime
    # Status of the newest relay attempt; null when nothing was relayed
    # (the hook had no relay URL when the request arrived).
    delivery_status: DeliveryState | None = None


class RecentCapture(CaptureSummary):
    """A summary that also names the hook it arrived on (for the overview)."""

    hook_name: str | None


class CurlExportRead(BaseModel):
    """A cURL command for one captured request. Nothing here is a secret that
    HookLens redacted: those headers are only listed by name."""

    command: str
    style: Literal["bash", "powershell"]
    # Everything that was left out or changed, in plain words.
    notes: list[str]
    redacted_headers: list[str]
    body_included: bool


class CaptureDetail(CaptureSummary):
    """Everything the request inspector needs.

    `body` is the request body as text when it is valid UTF-8 text
    (body_encoding "utf-8"), otherwise it is base64 (body_encoding "base64"),
    so binary data survives the trip through JSON.
    """

    headers: dict[str, str]
    query_params: dict[str, list[str]]
    body: str
    body_encoding: Literal["utf-8", "base64"]
