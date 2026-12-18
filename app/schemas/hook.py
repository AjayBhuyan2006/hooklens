from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    HttpUrl,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)

HookName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=100),
]


def _validate_http_url(value: str) -> str:
    """Accept only well-formed http/https URLs.

    This is syntax validation only. It does NOT stop requests to internal
    addresses; that is checked separately (relay_security.py) when a hook is saved
    and again, by the connection layer, whenever a request is sent.
    The original string is kept, so the URL is stored exactly as sent.
    """
    value = value.strip()
    try:
        HttpUrl(value)
    except ValidationError as exc:
        raise ValueError("relay_url must be a valid http or https URL") from exc
    return value


RelayUrl = Annotated[
    str,
    StringConstraints(max_length=2048),
    AfterValidator(_validate_http_url),
]


class HookCreate(BaseModel):
    """Request body for POST /api/hooks."""

    # Unknown fields (for example "token") are rejected instead of ignored.
    model_config = ConfigDict(extra="forbid")

    name: HookName | None = None
    relay_url: RelayUrl | None = None


class HookUpdate(BaseModel):
    """Request body for PATCH /api/hooks/{hook_id}.

    Every field is optional. Only fields the client actually sent are
    applied (see model_fields_set). Sending null clears name or relay_url.
    """

    model_config = ConfigDict(extra="forbid")

    name: HookName | None = None
    relay_url: RelayUrl | None = None
    is_active: bool | None = None
    # Switch HMAC signature checking on or off (needs a signing secret first).
    signature_required: bool | None = None

    @model_validator(mode="after")
    def reject_null_flags(self) -> "HookUpdate":
        for flag in ("is_active", "signature_required"):
            if flag in self.model_fields_set and getattr(self, flag) is None:
                raise ValueError(f"{flag} cannot be null")
        return self


class HookRead(BaseModel):
    """Response body for a hook. Contains no internal relationships."""

    id: int
    name: str | None
    token: str
    webhook_url: str
    relay_url: str | None
    is_active: bool
    # Whether a signing secret is set, and whether signatures are enforced.
    # The secret itself is never returned (only once, when it is created).
    has_signing_secret: bool
    signature_required: bool
    created_at: datetime
    # How many requests this hook has captured and when the newest arrived.
    capture_count: int = 0
    last_capture_at: datetime | None = None
    # not_configured: no relay URL. active: requests are forwarded.
    # paused: a relay URL is set but the hook is inactive, so nothing arrives or is forwarded.
    relay_status: Literal["not_configured", "active", "paused"] = "not_configured"


class SigningSecretRequest(BaseModel):
    """Optional body of PUT /api/hooks/{id}/signing-secret."""

    model_config = ConfigDict(extra="forbid")

    # Leave it out and HookLens generates a strong secret for you.
    secret: Annotated[str, StringConstraints(min_length=16, max_length=256)] | None = None

    @field_validator("secret")
    @classmethod
    def _not_blank(cls, value: str | None) -> str | None:
        # 16 spaces would pass the length check but is no secret at all.
        if value is not None and not value.strip():
            raise ValueError("The secret must not be blank")
        return value


class SigningSecretRead(BaseModel):
    # The generated secret, shown ONCE. null when you supplied your own secret.
    signing_secret: str | None
    hook: HookRead
