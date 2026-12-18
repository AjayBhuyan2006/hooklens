from pydantic import BaseModel, ConfigDict


class ReplayPreview(BaseModel):
    """What a replay of one capture would do. Never contains header values.

    Header NAMES are listed so the dashboard can tell the person which
    credentials can be sent again and which cannot.
    """

    can_replay: bool
    # Why a replay is not possible right now (None when it is). Safe to show.
    blocked_reason: str | None
    # Where the request would go (the hook's relay URL as configured today).
    destination_url: str | None
    method: str
    # Sensitive headers HookLens still holds (encrypted) and will send again.
    stored_secret_headers: list[str]
    # Sensitive headers whose original value was never kept. They are NOT sent
    # unless the person supplies a value for this replay.
    unavailable_headers: list[str]
    # Whether header values can be entered for a replay. They are queued in the
    # database encrypted, which needs RELAY_SECRET_KEY on the server.
    can_override_headers: bool


class ReplayRequest(BaseModel):
    """Optional body of POST .../replay.

    `header_overrides` maps header names to values used for THIS replay only:
    they are kept encrypted on the replay job only until it finishes, and are
    never logged or returned. Values are deliberately
    unconstrained here and checked in replay_service, because FastAPI's own
    validation errors echo the rejected input back to the caller.
    """

    model_config = ConfigDict(extra="forbid")

    header_overrides: dict[str, str] = {}
