"""Data retention: what is deleted, what is protected, statistics, per-user policy."""

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session, func, select

from app.core.config import Settings, get_settings
from app.models import Capture, DeliveryAttempt, DeliveryJob, Hook, RetentionRun, User
from app.services import retention_service
from tests.relay_support import Relay, make_hook, send

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def settings_with(**changes: Any) -> Settings:
    return get_settings().model_copy(update={"retention_interval_minutes": 60, **changes})


def run(engine: Engine, now: datetime = NOW, **changes: Any) -> RetentionRun | None:
    return retention_service.run_if_due(lambda: Session(engine), settings_with(**changes), lambda: now)


def count(engine: Engine, model: type) -> int:
    with Session(engine) as session:
        return session.exec(select(func.count()).select_from(model)).one()


def age(engine: Engine, capture_id: int, days: float, jobs_too: bool = True) -> None:
    """Make a capture (and by default its delivery jobs) `days` old at NOW."""
    when = NOW - timedelta(days=days)
    with Session(engine) as session:
        session.execute(text("UPDATE captures SET received_at = :t WHERE id = :i"), {"t": when, "i": capture_id})
        if jobs_too:
            session.execute(
                text("UPDATE delivery_jobs SET created_at = :t, updated_at = :t, next_attempt_at = :t WHERE capture_id = :i"),
                {"t": when, "i": capture_id},
            )
            session.execute(
                text("UPDATE delivery_attempts SET attempted_at = :t WHERE capture_id = :i"), {"t": when, "i": capture_id}
            )
        session.commit()


def exists(engine: Engine, capture_id: int) -> bool:
    with Session(engine) as session:
        return session.get(Capture, capture_id) is not None


def new_capture(client: TestClient, hook: dict[str, Any], drain: bool = True) -> int:
    return send(client, hook, drain=drain).json()["capture_id"]


@pytest.fixture
def hook(api_client: TestClient) -> dict[str, Any]:
    return make_hook(api_client, relay_url=None, name="retention")


def set_user_days(engine: Engine, days: int | None) -> None:
    with Session(engine) as session:
        session.execute(text("UPDATE users SET retention_days = :d"), {"d": days})
        session.commit()


# ------------------------------------------------------------------ defaults


def test_by_default_nothing_is_ever_deleted_and_no_run_is_recorded(api_client, hook, database_engine) -> None:
    cid = new_capture(api_client, hook)
    age(database_engine, cid, 5000)
    assert run(database_engine) is None  # retention_days = 0 means keep forever
    assert exists(database_engine, cid)
    assert count(database_engine, RetentionRun) == 0


def test_the_environment_default_is_keep_forever() -> None:
    assert get_settings().retention_days == 0


# -------------------------------------------------------- what gets deleted


def test_old_captures_are_deleted_and_recent_ones_kept(api_client, hook, database_engine) -> None:
    old = new_capture(api_client, hook)
    edge_inside = new_capture(api_client, hook)
    recent = new_capture(api_client, hook)
    age(database_engine, old, 40)
    age(database_engine, edge_inside, 29)
    age(database_engine, recent, 1)

    result = run(database_engine, retention_days=30)

    assert result is not None and result.status == "ok"
    assert result.captures_deleted == 1
    assert not exists(database_engine, old)
    assert exists(database_engine, edge_inside)
    assert exists(database_engine, recent)


def test_hooks_and_users_survive_a_cleanup(api_client, hook, database_engine) -> None:
    age(database_engine, new_capture(api_client, hook), 100)
    run(database_engine, retention_days=30)
    assert count(database_engine, Hook) == 1
    assert count(database_engine, User) == 1


def test_attempts_and_jobs_go_with_their_capture_and_are_counted(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    relayed = make_hook(api_client)
    relay.handler = lambda request: httpx.Response(200)
    cid = send(api_client, relayed).json()["capture_id"]
    api_client.post(f"/api/hooks/{relayed['id']}/captures/{cid}/replay")
    relay.drain()
    assert count(database_engine, DeliveryJob) == 2 and count(database_engine, DeliveryAttempt) == 2
    age(database_engine, cid, 90)

    result = run(database_engine, retention_days=30)

    assert (result.captures_deleted, result.jobs_deleted, result.attempts_deleted) == (1, 2, 2)
    assert count(database_engine, DeliveryJob) == 0 and count(database_engine, DeliveryAttempt) == 0
    assert result.skipped_unfinished == 0


def test_a_run_statistics_row_is_recorded(api_client, hook, database_engine) -> None:
    age(database_engine, new_capture(api_client, hook), 90)
    result = run(database_engine, retention_days=30)
    with Session(database_engine) as session:
        row = session.exec(select(RetentionRun)).one()
    assert row.id == result.id
    assert row.status == "ok" and row.error is None
    assert row.started_at == NOW and row.finished_at is not None
    assert row.captures_deleted == 1 and row.duration_ms is not None and row.duration_ms >= 0


# ------------------------------------------------- what must be protected


def test_a_capture_with_a_pending_delivery_is_kept_however_old(api_client, relay: Relay, database_engine) -> None:
    relayed = make_hook(api_client)
    cid = send(api_client, relayed, drain=False).json()["capture_id"]  # job stays pending
    age(database_engine, cid, 400)

    result = run(database_engine, retention_days=30)

    assert exists(database_engine, cid)
    assert result.captures_deleted == 0
    assert result.skipped_unfinished == 1  # reported, not silently ignored


def test_a_capture_with_a_job_being_processed_is_kept(api_client, relay: Relay, database_engine) -> None:
    relayed = make_hook(api_client)
    cid = send(api_client, relayed, drain=False).json()["capture_id"]
    age(database_engine, cid, 400)
    with Session(database_engine) as session:
        session.execute(text("UPDATE delivery_jobs SET status = 'processing', locked_at = :t"), {"t": NOW})
        session.commit()
    assert run(database_engine, retention_days=30).captures_deleted == 0
    assert exists(database_engine, cid)


def test_a_capture_waiting_for_a_scheduled_retry_is_kept(api_client, relay: Relay, database_engine) -> None:
    relay.configure(delivery_max_attempts=3)
    relay.handler = lambda request: httpx.Response(503)
    relayed = make_hook(api_client)
    cid = send(api_client, relayed).json()["capture_id"]  # attempt 1 failed, retry scheduled (pending)
    with Session(database_engine) as session:
        job = session.exec(select(DeliveryJob)).one()
        assert job.status.value == "pending" and job.current_attempt == 1
    age(database_engine, cid, 400)
    assert run(database_engine, retention_days=30).captures_deleted == 0
    assert exists(database_engine, cid)


def test_recent_delivery_activity_protects_an_old_capture_and_its_history(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    relayed = make_hook(api_client)
    relay.handler = lambda request: httpx.Response(200)
    cid = send(api_client, relayed).json()["capture_id"]
    age(database_engine, cid, 400, jobs_too=False)  # the request is old ...
    with Session(database_engine) as session:  # ... but its delivery was touched 2 days ago
        session.execute(
            text("UPDATE delivery_jobs SET updated_at = :t"), {"t": NOW - timedelta(days=2)}
        )
        session.commit()

    result = run(database_engine, retention_days=30)

    assert exists(database_engine, cid)
    assert count(database_engine, DeliveryAttempt) == 1  # delivery history was not cut short
    assert result.captures_deleted == 0 and result.skipped_unfinished == 1


def test_once_the_delivery_activity_is_old_too_the_whole_capture_goes(api_client, relay: Relay, database_engine) -> None:
    relayed = make_hook(api_client)
    relay.handler = lambda request: httpx.Response(200)
    cid = send(api_client, relayed).json()["capture_id"]
    age(database_engine, cid, 400)
    assert run(database_engine, retention_days=30).captures_deleted == 1
    assert not exists(database_engine, cid)


def test_a_permanently_failed_old_delivery_is_deleted_with_its_capture(api_client, relay: Relay, database_engine) -> None:
    relayed = make_hook(api_client)
    relay.handler = lambda request: httpx.Response(500)
    cid = send(api_client, relayed).json()["capture_id"]
    age(database_engine, cid, 400)
    assert run(database_engine, retention_days=30).captures_deleted == 1


def test_a_capture_locked_by_another_transaction_is_skipped_not_waited_for(
    api_client, hook, database_engine
) -> None:
    cid = new_capture(api_client, hook)
    age(database_engine, cid, 400)
    with Session(database_engine) as holder:
        holder.execute(select(Capture).where(Capture.id == cid).with_for_update())  # e.g. a replay in progress
        result = run(database_engine, retention_days=30)
        assert result.captures_deleted == 0
    assert exists(database_engine, cid)
    later = run(database_engine, now=NOW + timedelta(hours=2), retention_days=30)
    assert later.captures_deleted == 1


# ----------------------------------------------------------- per-user policy


def test_a_users_own_setting_overrides_the_server_default(api_client, other_client, database_engine) -> None:
    mine = make_hook(api_client, relay_url=None, name="mine")
    theirs = make_hook(other_client, relay_url=None, name="theirs")
    a = new_capture(api_client, mine)
    b = new_capture(other_client, theirs)
    age(database_engine, a, 20)
    age(database_engine, b, 20)
    with Session(database_engine) as session:
        session.execute(text("UPDATE users SET retention_days = 7 WHERE email = 'owner@example.com'"))
        session.commit()

    run(database_engine, retention_days=30)

    assert not exists(database_engine, a)  # 20 days > their own 7
    assert exists(database_engine, b)  # 20 days < the default 30


def test_a_user_policy_works_even_when_the_server_default_is_off(api_client, hook, database_engine) -> None:
    cid = new_capture(api_client, hook)
    age(database_engine, cid, 20)
    set_user_days(database_engine, 7)
    assert run(database_engine, retention_days=0).captures_deleted == 1
    assert not exists(database_engine, cid)


def test_one_users_policy_never_deletes_another_users_data(api_client, other_client, database_engine) -> None:
    mine = make_hook(api_client, relay_url=None)
    theirs = make_hook(other_client, relay_url=None)
    keep = [new_capture(other_client, theirs) for _ in range(3)]
    gone = new_capture(api_client, mine)
    for cid in (*keep, gone):
        age(database_engine, cid, 500)
    with Session(database_engine) as session:
        session.execute(text("UPDATE users SET retention_days = 30 WHERE email = 'owner@example.com'"))
        session.commit()

    run(database_engine)  # server default off: only the owner has a policy

    assert not exists(database_engine, gone)
    assert all(exists(database_engine, cid) for cid in keep)


# ------------------------------------------------------ batching and timing


def test_a_cleanup_works_in_batches_and_stops_at_the_batch_limit(api_client, hook, database_engine) -> None:
    ids = [new_capture(api_client, hook) for _ in range(7)]
    for cid in ids:
        age(database_engine, cid, 100)

    partial = run(database_engine, retention_days=30, retention_batch_size=2, retention_max_batches=2)
    assert partial.captures_deleted == 4
    assert count(database_engine, Capture) == 3

    rest = run(database_engine, now=NOW + timedelta(hours=2), retention_days=30, retention_batch_size=2, retention_max_batches=10)
    assert rest.captures_deleted == 3
    assert count(database_engine, Capture) == 0


def test_the_oldest_captures_are_deleted_first(api_client, hook, database_engine) -> None:
    a, b, c = (new_capture(api_client, hook) for _ in range(3))
    age(database_engine, a, 300)
    age(database_engine, b, 200)
    age(database_engine, c, 100)
    run(database_engine, retention_days=30, retention_batch_size=1, retention_max_batches=1)
    assert not exists(database_engine, a) and exists(database_engine, b) and exists(database_engine, c)


def test_a_second_check_inside_the_interval_does_nothing(api_client, hook, database_engine) -> None:
    age(database_engine, new_capture(api_client, hook), 100)
    assert run(database_engine, retention_days=30) is not None
    again = run(database_engine, now=NOW + timedelta(minutes=10), retention_days=30)
    assert again is None
    assert count(database_engine, RetentionRun) == 1
    after = run(database_engine, now=NOW + timedelta(minutes=61), retention_days=30)
    assert after is not None and count(database_engine, RetentionRun) == 2


def test_only_one_worker_runs_a_cleanup_at_a_time(api_client, hook, database_engine) -> None:
    age(database_engine, new_capture(api_client, hook), 100)
    with Session(database_engine) as other_worker:  # holds the advisory lock like a running worker would
        other_worker.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": retention_service.ADVISORY_LOCK_KEY})
        assert run(database_engine, retention_days=30) is None
    assert count(database_engine, Capture) == 1


def test_old_run_records_are_pruned(api_client, hook, database_engine) -> None:
    with Session(database_engine) as session:
        session.add(RetentionRun(started_at=NOW - timedelta(days=200), status="ok"))
        session.add(RetentionRun(started_at=NOW - timedelta(days=5), status="ok"))
        session.commit()
    run(database_engine, now=NOW, retention_days=30)
    with Session(database_engine) as session:
        starts = [r.started_at for r in session.exec(select(RetentionRun))]
    assert all(s > NOW - timedelta(days=90) for s in starts)
    assert len(starts) == 2


def test_a_failure_is_recorded_without_the_message_and_data_is_untouched(
    api_client, hook, database_engine, monkeypatch
) -> None:
    cid = new_capture(api_client, hook)
    age(database_engine, cid, 100)

    def boom(*args: Any, **kwargs: Any):
        raise RuntimeError("secret details that must not be stored")

    monkeypatch.setattr(retention_service, "delete_one_batch", boom)
    result = run(database_engine, retention_days=30)
    assert result.status == "error" and result.error == "RuntimeError"
    assert "secret" not in (result.error or "")
    assert exists(database_engine, cid)


def test_a_failed_batch_rolls_back_completely(api_client, hook, database_engine, monkeypatch) -> None:
    ids = [new_capture(api_client, hook) for _ in range(3)]
    for cid in ids:
        age(database_engine, cid, 100)
    real = retention_service.delete_one_batch

    def delete_then_fail(session, settings, now):
        real(session, settings, now)
        raise RuntimeError("after the delete, before the commit")

    monkeypatch.setattr(retention_service, "delete_one_batch", delete_then_fail)
    assert run(database_engine, retention_days=30).status == "error"
    assert count(database_engine, Capture) == 3  # nothing was committed


# ----------------------------------------------------- the worker's wrapper


def test_the_worker_check_never_raises(database_engine, monkeypatch) -> None:
    from app.worker import Worker

    def explode(*args: Any, **kwargs: Any):
        raise RuntimeError("anything")

    monkeypatch.setattr(retention_service, "run_if_due", explode)
    worker = Worker(settings=settings_with(), session_factory=lambda: Session(database_engine), secret_box=None)
    worker.run_retention()  # must not raise: a cleanup problem can never stop deliveries


def test_the_worker_runs_the_cleanup(api_client, hook, database_engine) -> None:
    from app.worker import Worker

    cid = new_capture(api_client, hook)
    with Session(database_engine) as session:
        session.execute(text("UPDATE captures SET received_at = now() - interval '100 days'"))
        session.commit()
    worker = Worker(settings=settings_with(retention_days=30), session_factory=lambda: Session(database_engine), secret_box=None)
    worker.run_retention()
    assert not exists(database_engine, cid)


# ---------------------------------------------------------------------- API

RETENTION = "/api/retention"


def test_the_settings_endpoint_reports_the_effective_policy(api_client, override_settings) -> None:
    override_settings(retention_days=0)
    data = api_client.get(RETENTION).json()
    assert data["enabled"] is False and data["effective_days"] is None and data["own_days"] is None
    assert data["server_default_days"] is None and data["max_days"] == 365

    override_settings(retention_days=90)
    data = api_client.get(RETENTION).json()
    assert data["enabled"] is True and data["effective_days"] == 90 and data["server_default_days"] == 90


def test_a_user_can_set_and_clear_their_own_period(api_client, override_settings) -> None:
    override_settings(retention_days=90)
    data = api_client.put(RETENTION, json={"days": 14}).json()
    assert data["own_days"] == 14 and data["effective_days"] == 14
    assert api_client.get(RETENTION).json()["own_days"] == 14
    cleared = api_client.put(RETENTION, json={"days": None}).json()
    assert cleared["own_days"] is None and cleared["effective_days"] == 90


@pytest.mark.parametrize("days", [0, -1, 366, 100000, "ten", 1.5])
def test_invalid_periods_are_rejected(api_client, days) -> None:
    assert api_client.put(RETENTION, json={"days": days}).status_code == 422


def test_the_period_may_not_exceed_the_server_maximum(api_client, override_settings) -> None:
    override_settings(retention_max_days=30)
    response = api_client.put(RETENTION, json={"days": 31})
    assert response.status_code == 422 and response.json()["code"] == "retention_too_long"
    assert api_client.put(RETENTION, json={"days": 30}).status_code == 200


def test_the_setting_is_per_user(api_client, other_client) -> None:
    api_client.put(RETENTION, json={"days": 5})
    assert other_client.get(RETENTION).json()["own_days"] is None


def test_the_endpoint_exposes_no_counts_of_other_users(api_client, other_client, hook, database_engine) -> None:
    age(database_engine, new_capture(api_client, hook), 100)
    run(database_engine, retention_days=30)
    text_ = other_client.get(RETENTION).text
    for key in ("captures_deleted", "jobs_deleted", "attempts_deleted", "skipped"):
        assert key not in text_
    assert other_client.get(RETENTION).json()["last_run_status"] == "ok"


def test_the_endpoint_requires_sign_in(anonymous_client) -> None:
    assert anonymous_client.get(RETENTION).status_code == 401
    assert anonymous_client.put(RETENTION, json={"days": 5}).status_code == 401


def test_the_server_refuses_a_default_above_its_own_maximum() -> None:
    with pytest.raises(ValueError):
        Settings(retention_days=500, retention_max_days=365, _env_file=None)
