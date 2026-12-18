"""Shared helpers for the delivery tests (relay, replay, worker).

No test touches the network. The destination is an httpx.MockTransport (a
function that plays the destination server) and DNS is faked.

How the pieces fit since Phase 7: the API only stores jobs. In these tests the
"worker" is `Relay.drain()`, which runs the real job processor against the real
test database (PostgreSQL) until no job is due, exactly as the worker process
would. `send()` and the replay helper call it for you, so most tests read like
"send a webhook, look at what the destination received". Pass drain=False to
look at the state before any worker has run.
"""

import socket
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine
from sqlmodel import Session

from app.core.config import Settings, get_settings
from app.core.secret_box import SecretBox
from app.core.time import utc_now
from app.main import app
from app.models import Capture
from app.services import job_processor

RELAY_URL = "https://relay.example.com/inbound"
PUBLIC_IP = "93.184.216.34"
HOOKS_URL = "/api/hooks"
SECRET_VALUE = "Bearer s3cr3t-relay-value"


def public_resolver(host, port, type=0):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, port))]


class Relay:
    """Plays the destination server and the worker for one test."""

    def __init__(self, engine: Engine, key: str | None) -> None:
        self.engine = engine
        self.requests: list[httpx.Request] = []
        self.handler: Callable[[httpx.Request], httpx.Response] = lambda request: httpx.Response(
            200, text="received"
        )
        self.resolver = public_resolver
        self.offset = timedelta(0)  # the test's clock runs this far ahead of real time
        self.worker_id = "test-worker"
        self.rng: Callable[[], float] = lambda: 0.5  # no jitter unless a test wants it
        self.settings: Settings = get_settings()
        # Most delivery tests are about one request: a failure is final. Tests
        # about retries raise this with configure(delivery_max_attempts=...).
        self.configure(relay_secret_key=key, delivery_max_attempts=1)

    def configure(self, **changes: Any) -> None:
        self.settings = self.settings.model_copy(update=changes)
        app.dependency_overrides[get_settings] = lambda: self.settings

    def now(self) -> datetime:
        return utc_now() + self.offset

    def advance(self, seconds: float) -> None:
        """Move the test's clock forward (to make a scheduled retry due)."""
        self.offset += timedelta(seconds=seconds)

    def _transport_handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.handler(request)

    def run_one(self, worker_id: str | None = None) -> bool:
        """What one loop of the worker does. False when nothing was due."""
        return job_processor.process_next_job(
            lambda: Session(self.engine),
            settings=self.settings,
            secret_box=SecretBox.from_key(self.settings.relay_secret_key),
            owner=worker_id or self.worker_id,
            now=self.now,
            transport=httpx.MockTransport(self._transport_handler),
            resolver=self.resolver,
            rng=self.rng,
        )

    def drain(self, limit: int = 50) -> int:
        """Process jobs until none is due. Returns how many were handled."""
        handled = 0
        while handled < limit and self.run_one():
            handled += 1
        return handled


_active: Relay | None = None


@pytest.fixture
def relay(api_client: TestClient, database_engine: Engine) -> Iterator[Relay]:
    global _active
    state = Relay(database_engine, key=Fernet.generate_key().decode())
    _active = state
    yield state
    _active = None
    app.dependency_overrides.pop(get_settings, None)


def drain_active() -> None:
    """Run the worker if the test uses the `relay` fixture (no-op otherwise)."""
    if _active is not None:
        _active.drain()


def make_hook(client: TestClient, relay_url: str | None = RELAY_URL, **extra: Any) -> dict[str, Any]:
    response = client.post(HOOKS_URL, json={"relay_url": relay_url, **extra})
    assert response.status_code == 201, response.text
    return response.json()


def send(
    client: TestClient, hook: dict[str, Any], method: str = "POST", *, drain: bool = True, **kwargs: Any
):
    """Send a webhook to the hook, then let the worker process what was queued."""
    response = client.request(method, f"/hook/{hook['token']}", **kwargs)
    if drain:
        drain_active()
    return response


def deliveries(client: TestClient, hook: dict[str, Any], capture_id: int) -> list[dict[str, Any]]:
    """Every attempt of the capture (flat, oldest first)."""
    response = client.get(f"{HOOKS_URL}/{hook['id']}/captures/{capture_id}/deliveries")
    assert response.status_code == 200, response.text
    return response.json()


def jobs(client: TestClient, hook: dict[str, Any], capture_id: int) -> list[dict[str, Any]]:
    """Every delivery job of the capture, each with its attempts."""
    response = client.get(f"{HOOKS_URL}/{hook['id']}/captures/{capture_id}/jobs")
    assert response.status_code == 200, response.text
    return response.json()


def only_attempt(client: TestClient, hook: dict[str, Any], response) -> dict[str, Any]:
    attempts = deliveries(client, hook, response.json()["capture_id"])
    assert len(attempts) == 1
    return attempts[0]


def stored_capture(engine: Engine, capture_id: int) -> Capture:
    with Session(engine) as session:
        capture = session.get(Capture, capture_id)
        assert capture is not None
        session.expunge(capture)
        return capture
