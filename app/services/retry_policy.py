"""When to retry a failed delivery, and how long to wait.

Pure functions (no database, no network), so the rules are easy to test.

Which failures are worth retrying? Those that may go away by themselves:
the destination is restarting (connection error), slow (timeout), overloaded
(429, 503) or broken for a moment (5xx). A 400, 401, 403 or 404 means the
request itself is wrong; sending the same thing again gives the same answer,
so those are NOT retried unless DELIVERY_EXTRA_RETRY_STATUS_CODES says so.
"""

import random
from collections.abc import Callable

from app.core.config import Settings

# What kind of failure an attempt had (set by delivery_service).
FAILURE_HTTP = "http"  # the destination answered, but not with 2xx
FAILURE_CONNECTION = "connection"  # could not connect / connection dropped
FAILURE_TIMEOUT = "timeout"
FAILURE_UNRESOLVED = "unresolved"  # DNS lookup failed
FAILURE_BLOCKED = "blocked"  # destination not allowed (private network ...)
FAILURE_INVALID = "invalid"  # the address cannot be used at all
FAILURE_UNEXPECTED = "unexpected"  # a bug on our side

RETRYABLE_STATUS_CODES = frozenset({408, 429})
_ALWAYS_RETRY_KINDS = frozenset({FAILURE_CONNECTION, FAILURE_TIMEOUT, FAILURE_UNRESOLVED})


def is_retryable(failure_kind: str, status_code: int | None, settings: Settings) -> bool:
    """Should a failed attempt be tried again (if tries are left)?"""
    if failure_kind in _ALWAYS_RETRY_KINDS:
        return True
    if failure_kind == FAILURE_HTTP and status_code is not None:
        return (
            status_code in RETRYABLE_STATUS_CODES
            or status_code >= 500
            or status_code in settings.extra_retry_status_codes
        )
    return False


def retry_delay_seconds(
    failed_attempt: int,
    settings: Settings,
    rng: Callable[[], float] = random.random,
) -> float:
    """Seconds to wait before the next try, after try number `failed_attempt` failed.

        delay = min(initial_delay * 2 ** (failed_attempt - 1), max_delay)

    so with the defaults: 5 s, 10 s, 20 s, 40 s ... capped at 300 s. Then a
    random jitter of +/- delivery_jitter_ratio is applied so that many
    deliveries that failed together (the destination went down) do not all
    come back at the same second ("thundering herd"). The jittered value is
    never above max_delay.
    """
    base = min(settings.delivery_initial_delay * (2 ** (failed_attempt - 1)), settings.delivery_max_delay)
    jitter = (rng() * 2 - 1) * settings.delivery_jitter_ratio  # between -ratio and +ratio
    return max(0.0, min(base * (1 + jitter), settings.delivery_max_delay))
