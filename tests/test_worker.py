"""Phase 7: the persistent delivery queue, the worker and automatic retries.

Everything runs against the real PostgreSQL test database (row locking cannot
be tested on SQLite). The destination is a mocked httpx transport and time is a
controllable clock (`Relay.advance`), so no test waits or touches the network.
"""

import threading
from collections.abc import Callable
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from app.core.config import Settings
from app.core.secret_box import SecretBox
from app.models import DeliveryAttempt, DeliveryJob
from app.services import delivery_service, job_processor, retry_policy
from app.worker import Worker
from tests.relay_support import (
    HOOKS_URL,
    RELAY_URL,
    Relay,
    deliveries,
    jobs,
    make_hook,
    send,
)


def only_job(engine: Engine) -> dict:
    with Session(engine) as session:
        job = session.exec(select(DeliveryJob)).one()
        return job.model_dump()


def job_states(engine: Engine) -> list[str]:
    with Session(engine) as session:
        return [j.status.value for j in session.exec(select(DeliveryJob).order_by(DeliveryJob.id))]


def queued(api_client: TestClient, relay: Relay, count: int = 1, **hook_kwargs) -> tuple[dict, list[int]]:
    hook = make_hook(api_client, **hook_kwargs)
    ids = [
        send(api_client, hook, json={"n": n}, drain=False).json()["capture_id"] for n in range(count)
    ]
    return hook, ids


# --------------------------------------------------------------------------
# Job creation
# --------------------------------------------------------------------------


def test_a_capture_creates_a_pending_job_and_nothing_is_sent_yet(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    hook, (capture_id,) = queued(api_client, relay)

    job = only_job(database_engine)
    assert job["capture_id"] == capture_id
    assert job["status"] == "pending"
    assert job["job_type"] == "initial_delivery"
    assert job["current_attempt"] == 0
    assert job["max_attempts"] == relay.settings.delivery_max_attempts
    assert job["destination_url"] == RELAY_URL
    assert job["lock_owner"] is None and job["locked_at"] is None
    assert relay.requests == []
    summary = api_client.get(f"{HOOKS_URL}/{hook['id']}/captures").json()[0]
    assert summary["delivery_status"] == "pending"


def test_no_job_without_a_relay_url(api_client: TestClient, relay: Relay, database_engine: Engine) -> None:
    hook = make_hook(api_client, relay_url=None)
    send(api_client, hook, json={})

    assert job_states(database_engine) == []


def test_job_creation_and_capture_share_one_transaction(
    api_client: TestClient, relay: Relay, database_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If creating the job fails, the capture is not stored either (and vice versa)."""
    from app.models import Capture
    from app.repositories import capture_repository

    hook = make_hook(api_client)
    original = capture_repository.save

    def broken_job_factory(session, capture, job_factory=None):
        def boom(capture_id):
            raise RuntimeError("job could not be created")

        return original(session, capture, job_factory=boom)

    monkeypatch.setattr(capture_repository, "save", broken_job_factory)
    with pytest.raises(RuntimeError):
        api_client.post(f"/hook/{hook['token']}", json={"x": 1})

    with Session(database_engine) as session:
        assert session.exec(select(Capture)).all() == []
        assert session.exec(select(DeliveryJob)).all() == []


def test_a_job_keeps_the_destination_chosen_at_capture_time(
    api_client: TestClient, relay: Relay
) -> None:
    hook, (capture_id,) = queued(api_client, relay)
    api_client.patch(f"{HOOKS_URL}/{hook['id']}", json={"relay_url": "https://new.example.com/x"})

    relay.drain()

    assert str(relay.requests[0].url) == RELAY_URL


# --------------------------------------------------------------------------
# Processing and success
# --------------------------------------------------------------------------


def test_the_worker_delivers_a_pending_job(api_client: TestClient, relay: Relay, database_engine: Engine) -> None:
    hook, (capture_id,) = queued(api_client, relay)

    assert relay.drain() == 1

    job = only_job(database_engine)
    assert job["status"] == "completed"
    assert job["current_attempt"] == 1
    assert job["completed_at"] is not None
    assert job["lock_owner"] is None and job["locked_at"] is None
    attempts = deliveries(api_client, hook, capture_id)
    assert [(a["job_attempt"], a["status"], a["response_status_code"]) for a in attempts] == [(1, "success", 200)]
    assert api_client.get(f"{HOOKS_URL}/{hook['id']}/captures").json()[0]["delivery_status"] == "success"


def test_the_job_is_processing_while_the_request_is_in_flight(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    hook, (capture_id,) = queued(api_client, relay)
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["job"] = only_job(database_engine)  # looked at while "sending"
        seen["state"] = api_client.get(f"{HOOKS_URL}/{hook['id']}/captures").json()[0]["delivery_status"]
        return httpx.Response(200)

    relay.handler = handler
    relay.drain()

    assert seen["job"]["status"] == "processing"
    assert seen["job"]["lock_owner"] == relay.worker_id
    assert seen["job"]["locked_at"] is not None
    assert seen["state"] == "processing"


def test_a_job_is_only_picked_up_once_it_is_due(api_client: TestClient, relay: Relay, database_engine: Engine) -> None:
    queued(api_client, relay)
    with Session(database_engine) as session:
        job = session.exec(select(DeliveryJob)).one()
        job.next_attempt_at = relay.now() + timedelta(minutes=10)
        session.add(job)
        session.commit()

    assert relay.drain() == 0
    relay.advance(601)
    assert relay.drain() == 1


def test_delivery_identifiers_are_sent_and_stay_stable_across_retries(
    api_client: TestClient, relay: Relay
) -> None:
    relay.configure(delivery_max_attempts=3)
    hook, (capture_id,) = queued(api_client, relay)
    relay.handler = lambda request: httpx.Response(503)
    relay.drain()
    relay.advance(10)
    relay.handler = lambda request: httpx.Response(200)
    relay.drain()

    first, second = relay.requests
    assert first.headers["x-hooklens-event-id"] == second.headers["x-hooklens-event-id"] == str(capture_id)
    assert first.headers["x-hooklens-delivery-id"] == second.headers["x-hooklens-delivery-id"]
    assert (first.headers["x-hooklens-attempt"], second.headers["x-hooklens-attempt"]) == ("1", "2")
    job = jobs(api_client, hook, capture_id)[0]
    assert first.headers["x-hooklens-delivery-id"] == job["delivery_id"]


def test_a_replay_has_the_same_event_id_but_a_new_delivery_id(api_client: TestClient, relay: Relay) -> None:
    hook, (capture_id,) = queued(api_client, relay)
    relay.drain()
    api_client.post(f"{HOOKS_URL}/{hook['id']}/captures/{capture_id}/replay")
    relay.drain()

    first, second = relay.requests
    assert first.headers["x-hooklens-event-id"] == second.headers["x-hooklens-event-id"]
    assert first.headers["x-hooklens-delivery-id"] != second.headers["x-hooklens-delivery-id"]
    assert second.headers["x-hooklens-attempt"] == "1"


def test_sender_supplied_hooklens_headers_are_not_forwarded(api_client: TestClient, relay: Relay) -> None:
    hook, _ = queued(api_client, relay, count=0)
    send(
        api_client, hook, json={}, drain=True,
        headers={"X-HookLens-Delivery-Id": "forged", "X-HookLens-Event-Id": "999"},
    )

    sent = relay.requests[0].headers
    assert sent["x-hooklens-delivery-id"] != "forged"
    assert sent["x-hooklens-event-id"] != "999"


# --------------------------------------------------------------------------
# Retries
# --------------------------------------------------------------------------


def failing_with(relay: Relay, exc: Exception) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exc

    relay.handler = handler


def test_a_connection_error_schedules_a_retry(api_client: TestClient, relay: Relay, database_engine: Engine) -> None:
    relay.configure(delivery_max_attempts=3, delivery_initial_delay=5)
    hook, (capture_id,) = queued(api_client, relay)
    failing_with(relay, httpx.ConnectError("refused"))

    relay.drain()

    job = only_job(database_engine)
    assert job["status"] == "pending"
    assert job["current_attempt"] == 1
    assert job["completed_at"] is None
    wait = (job["next_attempt_at"] - relay.now()).total_seconds()
    assert 4 < wait <= 5
    assert api_client.get(f"{HOOKS_URL}/{hook['id']}/captures").json()[0]["delivery_status"] == "retrying"
    assert relay.drain() == 0  # not due yet: no busy-looping


def test_a_retry_after_a_connection_error_can_succeed(api_client: TestClient, relay: Relay) -> None:
    relay.configure(delivery_max_attempts=3)
    hook, (capture_id,) = queued(api_client, relay)
    failing_with(relay, httpx.ConnectError("refused"))
    relay.drain()
    relay.handler = lambda request: httpx.Response(200)
    relay.advance(6)

    relay.drain()

    attempts = deliveries(api_client, hook, capture_id)
    assert [(a["job_attempt"], a["status"]) for a in attempts] == [(1, "failed"), (2, "success")]
    assert jobs(api_client, hook, capture_id)[0]["status"] == "completed"


def test_http_500_is_retried(api_client: TestClient, relay: Relay, database_engine: Engine) -> None:
    relay.configure(delivery_max_attempts=3)
    queued(api_client, relay)
    relay.handler = lambda request: httpx.Response(500, text="oops")

    relay.drain()

    assert only_job(database_engine)["status"] == "pending"


def test_a_timeout_is_retried(api_client: TestClient, relay: Relay, database_engine: Engine) -> None:
    relay.configure(delivery_max_attempts=3)
    queued(api_client, relay)
    failing_with(relay, httpx.ReadTimeout("slow"))

    relay.drain()

    assert only_job(database_engine)["status"] == "pending"


@pytest.mark.parametrize("status_code", [408, 429, 500, 502, 503, 504])
def test_temporary_http_statuses_are_retried(
    api_client: TestClient, relay: Relay, database_engine: Engine, status_code: int
) -> None:
    relay.configure(delivery_max_attempts=3)
    queued(api_client, relay)
    relay.handler = lambda request: httpx.Response(status_code)

    relay.drain()

    assert only_job(database_engine)["status"] == "pending"


@pytest.mark.parametrize("status_code", [400, 401, 403, 404, 410, 422])
def test_ordinary_client_errors_are_not_retried_by_default(
    api_client: TestClient, relay: Relay, database_engine: Engine, status_code: int
) -> None:
    relay.configure(delivery_max_attempts=5)
    hook, (capture_id,) = queued(api_client, relay)
    relay.handler = lambda request: httpx.Response(status_code)

    relay.drain()
    relay.advance(10_000)
    relay.drain()

    assert len(relay.requests) == 1
    job = only_job(database_engine)
    assert job["status"] == "failed"
    assert job["current_attempt"] == 1
    assert api_client.get(f"{HOOKS_URL}/{hook['id']}/captures").json()[0]["delivery_status"] == "failed"


def test_extra_retry_status_codes_can_be_configured(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    relay.configure(delivery_max_attempts=3, delivery_extra_retry_status_codes="404, 409")
    queued(api_client, relay)
    relay.handler = lambda request: httpx.Response(404)

    relay.drain()

    assert only_job(database_engine)["status"] == "pending"


def test_a_blocked_destination_is_not_retried(api_client: TestClient, relay: Relay, database_engine: Engine) -> None:
    relay.configure(delivery_max_attempts=5, relay_allow_private_destinations=False)
    queued(api_client, relay)
    relay.resolver = lambda host, port, type=0: [(2, 1, 6, "", ("10.0.0.5", port))]

    relay.drain()

    assert only_job(database_engine)["status"] == "failed"
    assert relay.requests == []


def test_after_the_last_attempt_the_job_fails_permanently(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    relay.configure(delivery_max_attempts=3)
    hook, (capture_id,) = queued(api_client, relay)
    relay.handler = lambda request: httpx.Response(503)

    for _ in range(6):
        relay.drain()
        relay.advance(1000)

    assert len(relay.requests) == 3  # exactly max_attempts, never more
    job = only_job(database_engine)
    assert job["status"] == "failed"
    assert job["current_attempt"] == 3
    assert job["completed_at"] is not None
    attempts = deliveries(api_client, hook, capture_id)
    assert [a["job_attempt"] for a in attempts] == [1, 2, 3]
    assert all(a["status"] == "failed" for a in attempts)
    assert api_client.get(f"{HOOKS_URL}/{hook['id']}/captures").json()[0]["delivery_status"] == "failed"


def test_backoff_grows_between_real_retries(api_client: TestClient, relay: Relay, database_engine: Engine) -> None:
    relay.configure(delivery_max_attempts=4, delivery_initial_delay=5, delivery_max_delay=300)
    queued(api_client, relay)
    relay.handler = lambda request: httpx.Response(503)
    waits = []
    for _ in range(3):
        relay.drain()
        job = only_job(database_engine)
        waits.append(round((job["next_attempt_at"] - relay.now()).total_seconds()))
        relay.advance(waits[-1] + 1)

    assert waits == [5, 10, 20]


def settings_with(**changes) -> Settings:
    return Settings(_env_file=None, **changes)  # type: ignore[call-arg]


def test_backoff_formula_doubles_and_is_capped() -> None:
    s = settings_with(delivery_initial_delay=5, delivery_max_delay=60, delivery_jitter_ratio=0)
    assert [retry_policy.retry_delay_seconds(n, s) for n in range(1, 7)] == [5, 10, 20, 40, 60, 60]


def test_jitter_stays_inside_its_range_and_never_beats_the_cap() -> None:
    s = settings_with(delivery_initial_delay=10, delivery_max_delay=100, delivery_jitter_ratio=0.2)
    assert retry_policy.retry_delay_seconds(1, s, lambda: 0.0) == pytest.approx(8)
    assert retry_policy.retry_delay_seconds(1, s, lambda: 0.5) == pytest.approx(10)
    assert retry_policy.retry_delay_seconds(1, s, lambda: 1.0) == pytest.approx(12)
    # at the cap the +20% would be 120 s: it is clipped to max_delay
    assert retry_policy.retry_delay_seconds(10, s, lambda: 1.0) == 100


def test_real_jitter_varies() -> None:
    s = settings_with(delivery_initial_delay=10, delivery_jitter_ratio=0.5)
    values = {retry_policy.retry_delay_seconds(1, s) for _ in range(20)}
    assert len(values) > 1
    assert all(5 <= v <= 15 for v in values)


@pytest.mark.parametrize(
    ("kind", "status", "expected"),
    [
        ("connection", None, True), ("timeout", None, True), ("unresolved", None, True),
        ("http", 408, True), ("http", 429, True), ("http", 500, True), ("http", 599, True),
        ("http", 400, False), ("http", 401, False), ("http", 403, False), ("http", 404, False),
        ("http", 301, False), ("blocked", None, False), ("invalid", None, False),
        ("unexpected", None, False),
    ],
)  # fmt: skip
def test_retry_classification(kind: str, status: int | None, expected: bool) -> None:
    assert retry_policy.is_retryable(kind, status, settings_with()) is expected


# --------------------------------------------------------------------------
# Several workers
# --------------------------------------------------------------------------


def test_several_workers_never_send_the_same_job_twice(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    queued(api_client, relay, count=24)
    barrier = threading.Barrier(4)
    errors: list[BaseException] = []

    def work(name: str) -> None:
        try:
            barrier.wait()
            while relay.run_one(name):
                pass
        except BaseException as exc:  # noqa: BLE001 - reported below
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(f"worker-{i}",)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)

    assert errors == []
    delivery_ids = [r.headers["x-hooklens-delivery-id"] for r in relay.requests]
    assert len(delivery_ids) == 24
    assert len(set(delivery_ids)) == 24  # every job exactly once
    with Session(database_engine) as session:
        assert {j.status.value for j in session.exec(select(DeliveryJob))} == {"completed"}
        attempts = session.exec(select(DeliveryAttempt)).all()
        assert len(attempts) == 24
        assert len({a.attempt_number for a in attempts if a.capture_id == attempts[0].capture_id}) == 1


def test_a_claimed_job_is_invisible_to_other_workers(api_client: TestClient, relay: Relay, database_engine: Engine) -> None:
    queued(api_client, relay)
    with Session(database_engine) as session:
        did, claimed = job_processor.claim_next_job(session, owner="A", now=relay.now(), settings=relay.settings)
    assert did and claimed is not None

    assert relay.run_one("B") is False  # nothing else is due; A's lease is fresh
    assert relay.requests == []


# --------------------------------------------------------------------------
# Crash recovery (stale leases)
# --------------------------------------------------------------------------


def abandon_job(relay: Relay, engine: Engine, owner: str = "dead-worker") -> job_processor.ClaimedJob:
    """A worker claims a job and then dies: nothing is ever recorded."""
    with Session(engine) as session:
        did, claimed = job_processor.claim_next_job(session, owner=owner, now=relay.now(), settings=relay.settings)
    assert claimed is not None
    return claimed


def test_a_job_with_a_fresh_lease_is_left_alone(api_client: TestClient, relay: Relay, database_engine: Engine) -> None:
    queued(api_client, relay)
    abandon_job(relay, database_engine)
    relay.advance(relay.settings.delivery_job_lock_timeout - 5)

    assert relay.drain() == 0
    assert only_job(database_engine)["lock_owner"] == "dead-worker"


def test_a_stale_lease_is_recovered_and_the_job_is_delivered(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    relay.configure(delivery_max_attempts=3)
    hook, (capture_id,) = queued(api_client, relay)
    abandon_job(relay, database_engine)
    relay.advance(relay.settings.delivery_job_lock_timeout + 1)

    relay.drain()

    attempts = deliveries(api_client, hook, capture_id)
    assert [(a["job_attempt"], a["status"]) for a in attempts] == [(1, "failed"), (2, "success")]
    assert attempts[0]["error_message"] == job_processor.LEASE_EXPIRED_MESSAGE
    assert [a["attempt_number"] for a in attempts] == [1, 2]
    job = only_job(database_engine)
    assert job["status"] == "completed"
    assert job["current_attempt"] == 2
    assert len(relay.requests) == 1


def test_a_job_that_keeps_killing_workers_stops_after_max_attempts(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    relay.configure(delivery_max_attempts=2)
    hook, (capture_id,) = queued(api_client, relay)
    for _ in range(2):  # two workers die on it
        abandon_job(relay, database_engine)
        relay.advance(relay.settings.delivery_job_lock_timeout + 1)
    relay.drain()

    job = only_job(database_engine)
    assert job["status"] == "failed"
    assert job["lock_owner"] is None
    assert relay.requests == []  # given up without sending a third time
    attempts = deliveries(api_client, hook, capture_id)
    assert [a["status"] for a in attempts] == ["failed", "failed"]
    assert api_client.get(f"{HOOKS_URL}/{hook['id']}/captures").json()[0]["delivery_status"] == "failed"


def test_a_worker_that_finishes_after_losing_its_lease_does_not_overwrite_the_new_owner(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    relay.configure(delivery_max_attempts=3)
    hook, (capture_id,) = queued(api_client, relay)
    slow = abandon_job(relay, database_engine, owner="slow-worker")
    relay.advance(relay.settings.delivery_job_lock_timeout + 1)
    with Session(database_engine) as session:
        _, new = job_processor.claim_next_job(session, owner="new-worker", now=relay.now(), settings=relay.settings)
    assert new is not None and new.job_attempt == 2

    outcome = delivery_service.AttemptOutcome(True, None, 200, "ok", None, 5)
    with Session(database_engine) as session:
        result = job_processor.finish_attempt(
            session, slow, outcome, owner="slow-worker", now=relay.now(), settings=relay.settings
        )

    assert result == "lease_lost"
    job = only_job(database_engine)
    assert (job["status"].value, job["lock_owner"], job["current_attempt"]) == ("processing", "new-worker", 2)
    first = deliveries(api_client, hook, capture_id)[0]
    assert first["status"] == "success"  # the request did happen; history says so


def test_claiming_skips_rows_another_worker_has_locked_instead_of_waiting(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    from sqlalchemy import text

    from app.repositories import job_repository

    queued(api_client, relay, count=2)
    with Session(database_engine) as s1, Session(database_engine) as s2:
        first = job_repository.claim_candidate(s1, now=relay.now(), lock_timeout_seconds=120)
        s2.exec(text("SET LOCAL lock_timeout = '1s'"))  # without SKIP LOCKED this would wait, then fail
        second = job_repository.claim_candidate(s2, now=relay.now(), lock_timeout_seconds=120)
    assert first is not None and second is not None
    assert first.id != second.id


def test_only_the_lock_owner_may_finish_a_job(api_client: TestClient, relay: Relay, database_engine: Engine) -> None:
    queued(api_client, relay)
    claimed = abandon_job(relay, database_engine, owner="A")
    outcome = delivery_service.AttemptOutcome(True, None, 200, "ok", None, 5)

    with Session(database_engine) as session:
        result = job_processor.finish_attempt(
            session, claimed, outcome, owner="B", now=relay.now(), settings=relay.settings
        )

    assert result == "lease_lost"
    assert only_job(database_engine)["status"].value == "processing"


def test_the_database_decides_who_claims_not_the_worker_clock(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    """Two claims on one job: the second one must find nothing."""
    queued(api_client, relay)
    with Session(database_engine) as s1, Session(database_engine) as s2:
        first = job_processor.claim_next_job(s1, owner="A", now=relay.now(), settings=relay.settings)
        second = job_processor.claim_next_job(s2, owner="B", now=relay.now(), settings=relay.settings)
    assert first[1] is not None
    assert second == (False, None)


# --------------------------------------------------------------------------
# Worker loop and shutdown
# --------------------------------------------------------------------------


def make_worker(relay: Relay, stop: threading.Event | None = None, **kwargs) -> Worker:
    return Worker(
        settings=relay.settings.model_copy(update={"worker_poll_interval": 0.05}),
        session_factory=lambda: Session(relay.engine),
        secret_box=SecretBox.from_key(relay.settings.relay_secret_key),
        worker_id="loop-worker",
        stop_event=stop,
        now=relay.now,
        transport=httpx.MockTransport(relay._transport_handler),
        resolver=relay.resolver,
        rng=relay.rng,
        **kwargs,
    )


def run_in_thread(worker: Worker) -> threading.Thread:
    thread = threading.Thread(target=worker.run, daemon=True)
    thread.start()
    return thread


def wait_until(check: Callable[[], bool], seconds: float = 10) -> bool:
    import time

    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


def test_the_worker_loop_picks_up_jobs_and_stops_when_asked(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    worker = make_worker(relay)
    thread = run_in_thread(worker)
    queued(api_client, relay, count=3)  # arrive while the worker is already running

    assert wait_until(lambda: job_states(database_engine) == ["completed"] * 3)
    worker.request_stop()
    thread.join(timeout=5)

    assert not thread.is_alive()


def test_a_stopped_worker_does_not_start_new_work(api_client: TestClient, relay: Relay, database_engine: Engine) -> None:
    queued(api_client, relay, count=2)
    stop = threading.Event()
    stop.set()
    worker = make_worker(relay, stop)

    worker.run()  # returns at once

    assert job_states(database_engine) == ["pending", "pending"]


def test_shutdown_lets_the_current_delivery_finish(api_client: TestClient, relay: Relay, database_engine: Engine) -> None:
    queued(api_client, relay, count=3)
    stop = threading.Event()
    worker = make_worker(relay, stop)

    def handler(request: httpx.Request) -> httpx.Response:
        stop.set()  # "SIGTERM" arrives while the first request is being sent
        return httpx.Response(200)

    relay.handler = handler
    worker.run()

    # The request in flight was completed and recorded; the others wait for the next start.
    assert job_states(database_engine) == ["completed", "pending", "pending"]
    assert only_attempts_count(database_engine) == 1


def only_attempts_count(engine: Engine) -> int:
    with Session(engine) as session:
        return len(session.exec(select(DeliveryAttempt)).all())


def test_the_worker_survives_a_database_error(api_client: TestClient, relay: Relay, monkeypatch: pytest.MonkeyPatch) -> None:
    from sqlalchemy.exc import OperationalError

    stop = threading.Event()
    worker = make_worker(relay, stop)
    calls = {"n": 0}

    def flaky() -> bool:
        calls["n"] += 1
        stop.set() if calls["n"] >= 2 else None
        raise OperationalError("SELECT 1", {}, Exception("db down"))

    monkeypatch.setattr(worker, "run_once", flaky)
    monkeypatch.setattr("app.worker.ERROR_PAUSE_SECONDS", 0.01)
    worker.settings = worker.settings.model_copy(update={"worker_poll_interval": 0.05})

    worker.run()  # must return normally, not raise

    assert calls["n"] >= 1


def test_worker_logging_does_not_print_destination_urls() -> None:
    import logging

    from app import worker

    worker.configure_logging()

    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING
    assert logging.getLogger("httpcore").getEffectiveLevel() >= logging.WARNING


def test_the_worker_picks_up_jobs_left_by_an_earlier_run(api_client: TestClient, relay: Relay, database_engine: Engine) -> None:
    """Jobs live in PostgreSQL, so a restart loses nothing."""
    queued(api_client, relay, count=2)  # "the worker was down meanwhile"

    worker = make_worker(relay)
    thread = run_in_thread(worker)
    assert wait_until(lambda: job_states(database_engine) == ["completed", "completed"])
    worker.request_stop()
    thread.join(timeout=5)


# --------------------------------------------------------------------------
# Replay as a job, and the API
# --------------------------------------------------------------------------


def test_replay_only_creates_a_job_and_sends_nothing_itself(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    hook, (capture_id,) = queued(api_client, relay)
    relay.drain()
    relay.requests.clear()

    response = api_client.post(f"{HOOKS_URL}/{hook['id']}/captures/{capture_id}/replay")

    assert response.status_code == 202
    assert relay.requests == []  # the API request did not forward anything
    assert job_states(database_engine) == ["completed", "pending"]
    assert response.json()["job_type"] == "replay"
    relay.drain()
    assert len(relay.requests) == 1


def test_a_replay_is_retried_like_any_other_job(api_client: TestClient, relay: Relay) -> None:
    relay.configure(delivery_max_attempts=3)
    hook, (capture_id,) = queued(api_client, relay)
    relay.drain()
    api_client.post(f"{HOOKS_URL}/{hook['id']}/captures/{capture_id}/replay")
    relay.handler = lambda request: httpx.Response(503)
    relay.drain()
    relay.handler = lambda request: httpx.Response(200)
    relay.advance(10)
    relay.drain()

    replay_job = jobs(api_client, hook, capture_id)[-1]
    assert replay_job["job_type"] == "replay"
    assert [a["status"] for a in replay_job["attempts"]] == ["failed", "success"]


def test_the_jobs_endpoint_lists_each_job_with_its_attempts(api_client: TestClient, relay: Relay) -> None:
    relay.configure(delivery_max_attempts=3)
    hook, (capture_id,) = queued(api_client, relay)
    relay.handler = lambda request: httpx.Response(500)
    relay.drain()

    (job,) = jobs(api_client, hook, capture_id)

    assert job["status"] == "pending"
    assert (job["current_attempt"], job["max_attempts"]) == (1, 3)
    assert job["next_attempt_at"] is not None
    assert len(job["attempts"]) == 1
    assert "lock_owner" not in job and "encrypted_overrides" not in job
    assert job["attempts"][0]["error_message"]


def test_the_jobs_endpoint_does_not_cross_hooks(api_client: TestClient, relay: Relay) -> None:
    first, (capture_id,) = queued(api_client, relay)
    second = make_hook(api_client)

    assert api_client.get(f"{HOOKS_URL}/{second['id']}/captures/{capture_id}/jobs").status_code == 404
    assert api_client.get(f"{HOOKS_URL}/{first['id']}/captures/99999/jobs").status_code == 404


def test_the_overview_lists_and_filters_jobs(api_client: TestClient, relay: Relay) -> None:
    relay.configure(delivery_max_attempts=2)
    hook = make_hook(api_client)
    send(api_client, hook, json={"a": 1}, drain=False)  # pending
    relay.drain()  # -> completed
    relay.handler = lambda request: httpx.Response(503)
    send(api_client, hook, json={"a": 2})  # -> retrying
    relay.handler = lambda request: httpx.Response(404)
    send(api_client, hook, json={"a": 3})  # -> failed
    send(api_client, hook, json={"a": 4}, drain=False)  # -> pending

    summary = api_client.get("/api/jobs/summary").json()
    assert summary == {"pending": 1, "retrying": 1, "processing": 0, "completed": 1, "failed": 1}

    everything = api_client.get("/api/jobs")
    assert everything.headers["x-total-count"] == "4"
    assert everything.json()[0]["id"] > everything.json()[-1]["id"]  # newest first
    for state in ("pending", "retrying", "completed", "failed"):
        response = api_client.get("/api/jobs", params={"state": state})
        assert response.headers["x-total-count"] == "1", state
        assert len(response.json()) == 1
    assert api_client.get("/api/jobs", params={"state": "bogus"}).status_code == 422
    assert api_client.get("/api/jobs", params={"limit": 0}).status_code == 422
    assert api_client.get("/api/jobs", params={"hook_id": 9999}).json() == []


def test_overview_rows_have_no_secrets(api_client: TestClient, relay: Relay) -> None:
    hook, _ = queued(api_client, relay)
    text = api_client.get("/api/jobs").text
    for forbidden in ("lock_owner", "encrypted_overrides", "relay_secrets", hook["token"]):
        assert forbidden not in text


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------


def test_defaults_match_the_documented_values(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "WORKER_POLL_INTERVAL", "DELIVERY_MAX_ATTEMPTS", "DELIVERY_INITIAL_DELAY",
        "DELIVERY_MAX_DELAY", "DELIVERY_JOB_LOCK_TIMEOUT",
    ):  # the test suite pins these; the defaults are what an empty environment gives
        monkeypatch.delenv(name)
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert (s.delivery_max_attempts, s.delivery_initial_delay, s.delivery_max_delay) == (5, 5.0, 300.0)
    assert s.worker_poll_interval == 2.0
    assert s.delivery_job_lock_timeout == 120.0


def test_settings_are_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DELIVERY_MAX_ATTEMPTS", "9")
    monkeypatch.setenv("WORKER_POLL_INTERVAL", "0.5")
    monkeypatch.setenv("DELIVERY_EXTRA_RETRY_STATUS_CODES", "404,409")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.delivery_max_attempts == 9
    assert s.worker_poll_interval == 0.5
    assert s.extra_retry_status_codes == frozenset({404, 409})


@pytest.mark.parametrize(
    "changes",
    [
        {"delivery_max_attempts": 0},
        {"delivery_initial_delay": -1},
        {"delivery_job_lock_timeout": 0},
        {"delivery_job_lock_timeout": 20, "relay_timeout_seconds": 15},  # must outlast a request
        {"delivery_extra_retry_status_codes": "200"},
        {"delivery_extra_retry_status_codes": "abc"},
    ],
)
def test_invalid_worker_settings_are_rejected(changes: dict) -> None:
    with pytest.raises(ValueError):
        Settings(_env_file=None, **changes)  # type: ignore[call-arg]
