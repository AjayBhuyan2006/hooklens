"""The delivery worker: a separate process that sends the queued deliveries.

Run it next to the API (each in its own terminal):

    python -m app.worker

It polls PostgreSQL for due jobs, claims one, sends it, records the result and
repeats. Start as many worker processes as you like; the database makes sure no
two of them ever work on the same job at the same time.

Stop it with Ctrl+C (or SIGTERM, which is what `docker stop` sends). It then
finishes the delivery it is sending and exits. If it is killed harder than
that, the job it held becomes available to another worker after the lock
timeout (DELIVERY_JOB_LOCK_TIMEOUT).
"""

import logging
import os
import random
import signal
import socket
import threading
import time
import uuid
from collections.abc import Callable
from datetime import datetime
from types import FrameType

import httpx
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session

from app.core.config import Settings, get_settings
from app.core.logging_config import configure_logging
from app.core.secret_box import SecretBox
from app.core.time import utc_now
from app.database.connection import get_engine
from app.services import job_processor, relay_security, retention_service

logger = logging.getLogger("hooklens.worker")

# After a database error (for example PostgreSQL restarting) wait at least this
# long before trying again.
ERROR_PAUSE_SECONDS = 5.0

# How often the worker asks "is a retention cleanup due?".
RETENTION_CHECK_SECONDS = 60.0


def make_worker_id() -> str:
    """Unique per process; stored on jobs as the lock owner (shown in logs only)."""
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


class Worker:
    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: Callable[[], Session],
        secret_box: SecretBox | None,
        worker_id: str | None = None,
        stop_event: threading.Event | None = None,
        now: Callable[[], datetime] = utc_now,
        transport: httpx.BaseTransport | None = None,
        resolver: relay_security.Resolver | None = None,
        rng: Callable[[], float] = random.random,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.secret_box = secret_box
        self.worker_id = worker_id or make_worker_id()
        self.stop_event = stop_event or threading.Event()
        self._now = now
        self._transport = transport
        self._resolver = resolver
        self._rng = rng

    def request_stop(self) -> None:
        """Ask the loop to end after the delivery it is working on."""
        self.stop_event.set()

    def run_once(self) -> bool:
        """Process at most one due job. False means there was nothing to do."""
        return job_processor.process_next_job(
            self.session_factory,
            settings=self.settings,
            secret_box=self.secret_box,
            owner=self.worker_id,
            now=self._now,
            transport=self._transport,
            resolver=self._resolver,
            rng=self._rng,
        )

    def run_retention(self) -> None:
        """Delete old captures if a cleanup is due (see retention_service). Never raises."""
        try:
            retention_service.run_if_due(self.session_factory, self.settings, self._now)
        except SQLAlchemyError as exc:
            logger.error("Database error during the retention check (%s)", type(exc).__name__)
        except Exception as exc:  # a cleanup problem must never stop deliveries
            logger.error("Retention check failed (%s)", type(exc).__name__)

    def beat(self) -> None:
        """Touch the heartbeat file (if configured) so a health check can see the loop is alive."""
        path = self.settings.worker_heartbeat_file
        if not path:
            return
        try:
            with open(path, "a"):
                os.utime(path)
        except OSError as exc:
            logger.warning("Cannot write the heartbeat file (%s)", type(exc).__name__)

    def run(self) -> None:
        """Work until stop is requested."""
        logger.info(
            "Worker %s started (polling every %gs)", self.worker_id, self.settings.worker_poll_interval,
            extra={"worker_id": self.worker_id},
        )
        next_retention_check = 0.0
        while not self.stop_event.is_set():
            self.beat()
            if time.monotonic() >= next_retention_check:
                self.run_retention()
                # Cheap (one query), so ask about once a minute; the real interval is
                # RETENTION_INTERVAL_MINUTES, enforced through the database.
                next_retention_check = time.monotonic() + RETENTION_CHECK_SECONDS
            try:
                busy = self.run_once()
            except SQLAlchemyError as exc:
                # Database unreachable or a transient conflict. Never crash on it:
                # jobs stay in the database and are picked up once it is back.
                logger.error("Database error in the worker loop (%s); pausing", type(exc).__name__)
                self.stop_event.wait(max(self.settings.worker_poll_interval, ERROR_PAUSE_SECONDS))
                continue
            except Exception as exc:  # noqa: BLE001 - last line of defence
                # An unexpected bug must not kill the worker: log the class and where,
                # wait, and go on. (The job's lease expires and it is retried or failed.)
                logger.error("Unexpected error in the worker loop (%s); pausing", type(exc).__name__, exc_info=True)
                self.stop_event.wait(max(self.settings.worker_poll_interval, ERROR_PAUSE_SECONDS))
                continue
            if not busy:
                # Nothing due. Sleep, but wake at once if asked to stop.
                self.stop_event.wait(self.settings.worker_poll_interval)
        logger.info("Worker %s stopped", self.worker_id, extra={"worker_id": self.worker_id})


def main() -> int:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format)
    secret_box = SecretBox.from_key(settings.relay_secret_key)  # key already validated by Settings
    engine = get_engine()
    worker = Worker(
        settings=settings,
        session_factory=lambda: Session(engine),
        secret_box=secret_box,
    )

    def handle_signal(signum: int, frame: FrameType | None) -> None:
        if worker.stop_event.is_set():
            raise SystemExit(1)  # second Ctrl+C: stop right now
        logger.info("Stop requested; finishing the current delivery first (press Ctrl+C again to force)")
        worker.request_stop()

    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):  # SIGBREAK exists on Windows only
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), handle_signal)

    worker.run()
    engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
