"""A request id that follows one request through every log line.

The id comes from the caller's X-Request-ID header when it looks harmless,
otherwise it is generated. It is sent back in the response, so a person who
reports a problem can quote it and the matching log lines can be found.
"""

import re
import uuid
from contextvars import ContextVar

_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)

# Only short, plain ids are accepted from outside: no spaces, quotes or line
# breaks, so a caller cannot forge log lines through this header.
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


def new_request_id(incoming: str | None = None) -> str:
    if incoming and _SAFE_ID.match(incoming):
        return incoming
    return uuid.uuid4().hex


def current_request_id() -> str | None:
    return _request_id.get()


def set_request_id(value: str | None):
    """Returns a token for reset_request_id."""
    return _request_id.set(value)


def reset_request_id(token) -> None:
    _request_id.reset(token)
