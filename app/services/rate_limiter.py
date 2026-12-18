"""Rate limiting with counters in PostgreSQL (a "fixed window" counter).

Why PostgreSQL and not memory: the API may run as several processes (uvicorn
--workers, several containers). A counter kept in each process's memory would
give every process its own allowance, so the real limit would be N times too
high. All processes share the database, so they share the counters, and no
extra service (Redis) is needed.

How it works: time is cut into windows of `seconds`. A request adds 1 to the
counter of (key, current window) with ONE atomic statement
(INSERT ... ON CONFLICT DO UPDATE ... RETURNING), so two simultaneous requests
can never both read the same old value. When the counter passes the limit the
request is refused with HTTP 429 until the next window starts.

Known trade-off of fixed windows: a client can use up the limit at the end of
one window and again at the start of the next (up to twice the limit in a
short burst). That is acceptable for abuse protection; it is not a billing meter.

The counters are written in their OWN short transaction, so a refused request
still counts even though the request's main transaction is never committed.
"""

import hashlib
import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session

from app.core.config import Settings
from app.models.rate_limit import RateLimitCounter

# Old windows are removed roughly once per 100 requests.
CLEANUP_PROBABILITY = 0.01
# Must be longer than the longest allowed window (settings accept at most 86400
# seconds), or a cleanup could delete a counter that is still in use.
KEEP_WINDOWS_FOR = timedelta(days=2)


class RateLimitExceededError(Exception):
    def __init__(self, retry_after: int) -> None:
        super().__init__("rate limit exceeded")
        self.retry_after = retry_after


@dataclass(frozen=True)
class Limit:
    count: int
    seconds: int

    @classmethod
    def parse(cls, spec: str) -> "Limit":
        count, seconds = spec.split("/")
        return cls(int(count), int(seconds))


def hashed(value: str) -> str:
    """Counter keys never contain raw emails or webhook tokens."""
    return hashlib.sha256(value.encode()).hexdigest()[:32]


def hit(
    session: Session,
    *,
    key: str,
    limit: Limit,
    now: datetime | None = None,
) -> int:
    """Count one use of `key`. Raises RateLimitExceededError over the limit.

    Returns how many uses are left in this window.
    """
    moment = now or datetime.now(UTC)
    epoch = int(moment.timestamp())
    window_start = datetime.fromtimestamp(epoch - epoch % limit.seconds, UTC)

    table = RateLimitCounter.__table__
    statement = (
        insert(table)
        .values(key=key, window_start=window_start, count=1)
        .on_conflict_do_update(
            index_elements=[table.c.key, table.c.window_start],
            set_={"count": table.c.count + 1},
        )
        .returning(table.c.count)
    )
    # A separate session on the same database: commits independently.
    with Session(session.get_bind()) as own:
        used = own.execute(statement).scalar_one()
        if random.random() < CLEANUP_PROBABILITY:  # noqa: S311 - not security related
            own.execute(delete(table).where(table.c.window_start < moment - KEEP_WINDOWS_FOR))
        own.commit()

    if used > limit.count:
        retry_after = max(1, int(window_start.timestamp()) + limit.seconds - epoch)
        raise RateLimitExceededError(retry_after)
    return limit.count - used


def enforce(
    session: Session, settings: Settings, rule: str, subject: str, *, now: datetime | None = None
) -> None:
    """Apply one named rule (see the RATE_LIMIT_* settings) to a subject such
    as an IP address, a user id or a hashed token."""
    if not settings.rate_limit_enabled:
        return
    limit = Limit.parse(getattr(settings, f"rate_limit_{rule}"))
    hit(session, key=f"{rule}:{subject}", limit=limit, now=now)
