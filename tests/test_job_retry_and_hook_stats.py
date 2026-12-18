"""Manual retry of permanently failed deliveries, delivery-list filters, and hook statistics."""

from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine
from sqlmodel import Session, func, select

from app.models import DeliveryAttempt, DeliveryJob
from tests.relay_support import Relay, deliveries, make_hook, send

JOBS = "/api/jobs"


def retry(client: TestClient, job_id: int, body: Any = {"confirm": True}):  # noqa: B006
    return client.post(f"{JOBS}/{job_id}/retry", json=body)


def failed_capture(client: TestClient, relay: Relay, hook: dict[str, Any]) -> tuple[int, int]:
    relay.handler = lambda request: httpx.Response(500, text="broken upstream")
    capture_id = send(client, hook).json()["capture_id"]
    job = client.get(JOBS, params={"state": "failed"}).json()[0]
    return capture_id, job["id"]


def count(engine: Engine, model: type) -> int:
    with Session(engine) as session:
        return session.exec(select(func.count()).select_from(model)).one()


# ------------------------------------------------------------------- retry


def test_a_failed_delivery_can_be_retried_and_history_is_preserved(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    hook = make_hook(api_client)
    capture_id, job_id = failed_capture(api_client, relay, hook)
    before = deliveries(api_client, hook, capture_id)
    assert len(before) == 1

    relay.handler = lambda request: httpx.Response(200, text="ok now")
    response = retry(api_client, job_id)
    assert response.status_code == 202
    new = response.json()
    assert new["id"] != job_id and new["job_type"] == "manual_retry" and new["status"] == "pending"
    relay.drain()

    after = deliveries(api_client, hook, capture_id)
    assert len(after) == 2
    assert after[0] == before[0]  # the first attempt is untouched
    assert after[1]["kind"] == "manual_retry" and after[1]["status"] == "success"
    assert count(database_engine, DeliveryJob) == 2
    old = next(j for j in api_client.get(JOBS).json() if j["id"] == job_id)
    assert old["status"] == "failed"  # the old job is still failed, not rewritten


def test_retry_goes_to_the_current_relay_url(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    capture_id, job_id = failed_capture(api_client, relay, hook)
    api_client.patch(f"/api/hooks/{hook['id']}", json={"relay_url": "https://new.example.com/in"})
    relay.handler = lambda request: httpx.Response(200)
    assert retry(api_client, job_id).status_code == 202
    relay.drain()
    assert str(relay.requests[-1].url).startswith("https://new.example.com/in")


def test_a_second_retry_is_refused_so_no_duplicate_jobs_exist(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    hook = make_hook(api_client)
    _, job_id = failed_capture(api_client, relay, hook)
    assert retry(api_client, job_id).status_code == 202
    second = retry(api_client, job_id)
    assert second.status_code == 409 and second.json()["code"] == "superseded"
    assert count(database_engine, DeliveryJob) == 2


def test_a_retried_job_that_fails_again_can_be_retried_again(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    capture_id, job_id = failed_capture(api_client, relay, hook)
    new_id = retry(api_client, job_id).json()["id"]
    relay.drain()  # fails again (handler still 500)
    assert api_client.get(JOBS, params={"state": "failed"}).json()[0]["id"] == new_id
    assert retry(api_client, new_id).status_code == 202
    # Two attempts so far (the original and the first retry); the second retry is queued, not yet sent.
    assert len(deliveries(api_client, hook, capture_id)) == 2


def test_only_failed_jobs_can_be_retried(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    relay.handler = lambda request: httpx.Response(200)
    send(api_client, hook)
    ok = api_client.get(JOBS, params={"state": "completed"}).json()[0]["id"]
    queued = send(api_client, hook, drain=False)
    pending = api_client.get(JOBS, params={"state": "pending"}).json()[0]["id"]
    assert queued.status_code == 200
    for job_id in (ok, pending):
        response = retry(api_client, job_id)
        assert response.status_code == 409 and response.json()["code"] == "not_failed"


def test_a_replay_made_after_the_failure_supersedes_the_retry(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    capture_id, job_id = failed_capture(api_client, relay, hook)
    assert api_client.post(f"/api/hooks/{hook['id']}/captures/{capture_id}/replay").status_code == 202
    relay.drain()
    assert retry(api_client, job_id).json()["code"] == "superseded"


def test_confirmation_is_required(api_client: TestClient, relay: Relay, database_engine: Engine) -> None:
    hook = make_hook(api_client)
    _, job_id = failed_capture(api_client, relay, hook)
    for body in ({}, {"confirm": False}, {"confirm": "yes please"}, None):
        assert retry(api_client, job_id, body).status_code == 422
    assert count(database_engine, DeliveryJob) == 1


def test_other_users_failed_jobs_cannot_be_retried(api_client, other_client, relay: Relay, database_engine) -> None:
    hook = make_hook(api_client)
    _, job_id = failed_capture(api_client, relay, hook)
    assert retry(other_client, job_id).status_code == 404
    assert retry(api_client, job_id + 1000).status_code == 404
    assert count(database_engine, DeliveryJob) == 1


def test_retry_requires_sign_in_and_csrf_header(anonymous_client, api_client, relay: Relay) -> None:
    hook = make_hook(api_client)
    _, job_id = failed_capture(api_client, relay, hook)
    assert retry(anonymous_client, job_id).status_code == 401
    no_header = TestClient(anonymous_client.app)
    assert no_header.post(f"{JOBS}/{job_id}/retry", json={"confirm": True}).status_code in (401, 403)


def test_retry_is_refused_when_the_hook_is_inactive_or_has_no_relay(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    _, job_id = failed_capture(api_client, relay, hook)
    api_client.patch(f"/api/hooks/{hook['id']}", json={"is_active": False})
    assert retry(api_client, job_id).status_code == 409
    api_client.patch(f"/api/hooks/{hook['id']}", json={"is_active": True, "relay_url": None})
    assert retry(api_client, job_id).status_code == 409


# ----------------------------------------------------- delivery list fields


def test_job_summaries_show_the_destination_response_and_can_retry(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    _, job_id = failed_capture(api_client, relay, hook)
    row = api_client.get(JOBS, params={"state": "failed"}).json()[0]
    assert row["id"] == job_id
    assert row["last_response_status_code"] == 500
    assert row["last_response_preview"] == "broken upstream"
    assert row["can_retry"] is True

    retry(api_client, job_id)
    rows = {r["id"]: r for r in api_client.get(JOBS).json()}
    assert rows[job_id]["can_retry"] is False  # superseded


def test_a_long_response_preview_is_clipped_in_the_list(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    relay.handler = lambda request: httpx.Response(500, text="x" * 3000)
    send(api_client, hook)
    row = api_client.get(JOBS, params={"state": "failed"}).json()[0]
    assert len(row["last_response_preview"]) <= 203  # 200 characters plus an ellipsis
    assert row["last_response_preview"].endswith("...")


def test_state_filters_and_total_count(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    relay.handler = lambda request: httpx.Response(200)
    send(api_client, hook)
    relay.handler = lambda request: httpx.Response(500)
    send(api_client, hook)
    send(api_client, hook, drain=False)
    for state, expected in (("completed", 1), ("failed", 1), ("pending", 1)):
        response = api_client.get(JOBS, params={"state": state})
        assert len(response.json()) == expected
        assert response.headers["x-total-count"] == str(expected)
    assert api_client.get(JOBS, params={"state": "bogus"}).status_code == 422


def test_the_attempt_count_never_decreases_after_a_retry(api_client: TestClient, relay: Relay, database_engine) -> None:
    hook = make_hook(api_client)
    _, job_id = failed_capture(api_client, relay, hook)
    attempts_before = count(database_engine, DeliveryAttempt)
    retry(api_client, job_id)
    relay.drain()
    assert count(database_engine, DeliveryAttempt) == attempts_before + 1


# -------------------------------------------------------------- hook stats


def test_hook_list_has_capture_count_last_capture_and_relay_status(api_client: TestClient) -> None:
    empty = make_hook(api_client, relay_url=None, name="empty")
    busy = make_hook(api_client, relay_url="https://relay.example.com/in", name="busy")
    for _ in range(3):
        send(api_client, busy, drain=False)
    paused = make_hook(api_client, relay_url="https://relay.example.com/in", name="paused")
    api_client.patch(f"/api/hooks/{paused['id']}", json={"is_active": False})

    rows = {h["name"]: h for h in api_client.get("/api/hooks").json()}
    assert rows["empty"]["capture_count"] == 0 and rows["empty"]["last_capture_at"] is None
    assert rows["empty"]["relay_status"] == "not_configured"
    assert rows["busy"]["capture_count"] == 3 and rows["busy"]["last_capture_at"]
    assert rows["busy"]["relay_status"] == "active"
    assert rows["paused"]["relay_status"] == "paused"
    assert empty["id"] != busy["id"]


def test_hook_stats_count_only_that_hooks_captures(api_client, other_client) -> None:
    mine = make_hook(api_client, relay_url=None, name="mine")
    theirs = make_hook(other_client, relay_url=None, name="theirs")
    send(api_client, mine, drain=False)
    for _ in range(4):
        send(other_client, theirs, drain=False)
    assert api_client.get("/api/hooks").json()[0]["capture_count"] == 1
    assert api_client.get(f"/api/hooks/{mine['id']}").json()["capture_count"] == 1


def test_hook_search_filter_and_sort(api_client: TestClient) -> None:
    a = make_hook(api_client, relay_url=None, name="Alpha Stripe")
    b = make_hook(api_client, relay_url=None, name="beta github")
    c = make_hook(api_client, relay_url=None, name="Gamma STRIPE test")
    api_client.patch(f"/api/hooks/{c['id']}", json={"is_active": False})

    def names(**params: Any) -> list[str]:
        response = api_client.get("/api/hooks", params=params)
        assert response.status_code == 200
        return [h["name"] for h in response.json()]

    assert names(q="stripe") == ["Gamma STRIPE test", "Alpha Stripe"]
    assert names(q="stripe", active="true") == ["Alpha Stripe"]
    assert names(active="false") == ["Gamma STRIPE test"]
    assert names(sort="created_asc") == ["Alpha Stripe", "beta github", "Gamma STRIPE test"]
    assert names(sort="created_desc") == ["Gamma STRIPE test", "beta github", "Alpha Stripe"]
    assert names(q="%") == []  # wildcards are literal
    assert api_client.get("/api/hooks", params={"q": "stripe"}).headers["x-total-count"] == "2"
    assert api_client.get("/api/hooks", params={"sort": "name"}).status_code == 422
    assert a["id"] and b["id"]


def test_hook_search_only_sees_own_hooks(api_client, other_client) -> None:
    make_hook(other_client, relay_url=None, name="stripe theirs")
    assert api_client.get("/api/hooks", params={"q": "stripe"}).json() == []


def test_hook_list_uses_a_constant_number_of_queries(api_client: TestClient, database_engine: Engine) -> None:
    from sqlalchemy import event

    def statements() -> int:
        seen: list[str] = []
        listener = lambda conn, cursor, statement, *a: seen.append(statement)  # noqa: E731
        event.listen(database_engine, "before_cursor_execute", listener)
        try:
            assert api_client.get("/api/hooks").status_code == 200
        finally:
            event.remove(database_engine, "before_cursor_execute", listener)
        return len(seen)

    hooks = [make_hook(api_client, relay_url=None, name=f"h{i}") for i in range(2)]
    send(api_client, hooks[0], drain=False)
    few = statements()
    for i in range(15):
        extra = make_hook(api_client, relay_url=None, name=f"more{i}")
        send(api_client, extra, drain=False)
    assert statements() == few


@pytest.mark.parametrize("params", [{"q": ""}, {"active": "maybe"}, {"limit": 0}])
def test_invalid_hook_list_params_are_rejected(api_client, params) -> None:
    assert api_client.get("/api/hooks", params=params).status_code == 422
