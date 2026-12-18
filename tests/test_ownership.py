"""Phase 8: every hook, capture, delivery and job belongs to one user.

The rule under test: a user can reach only their own data, and asking for
somebody else's gives exactly the same answer as asking for something that
does not exist (404), so ids cannot be probed to learn what exists.
"""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlmodel import Session, select

from app.claim_legacy_hooks import claim
from app.models import Capture, Hook, User
from tests.relay_support import Relay, make_hook, send


@pytest.fixture
def two_users(api_client: TestClient, other_client: TestClient, relay: Relay):
    """owner has a hook with one captured request; `other` has nothing yet."""
    hook = make_hook(api_client, name="owners-hook")
    response = send(api_client, hook, json={"event": "paid"})
    assert response.status_code == 200
    return api_client, other_client, hook, response.json()["capture_id"]


def foreign_requests(hook: dict[str, Any], capture_id: int):
    base = f"/api/hooks/{hook['id']}"
    cap = f"{base}/captures/{capture_id}"
    return [
        ("GET", base, None),
        ("PATCH", base, {"name": "stolen"}),
        ("DELETE", base, None),
        ("PUT", f"{base}/signing-secret", None),
        ("DELETE", f"{base}/signing-secret", None),
        ("GET", f"{base}/captures", None),
        ("GET", cap, None),
        ("GET", f"{cap}/deliveries", None),
        ("GET", f"{cap}/jobs", None),
        ("GET", f"{cap}/replay", None),
        ("POST", f"{cap}/replay", None),
    ]


def test_another_user_gets_404_for_every_route_of_a_hook(two_users, relay: Relay) -> None:
    owner, other, hook, capture_id = two_users

    for method, url, body in foreign_requests(hook, capture_id):
        kwargs = {"json": body} if body is not None else {}
        response = other.request(method, url, **kwargs)
        assert response.status_code == 404, (method, url, response.text)

    # Nothing was changed or queued by those attempts.
    still = owner.get(f"/api/hooks/{hook['id']}").json()
    assert still["name"] == "owners-hook"
    jobs = owner.get(f"/api/hooks/{hook['id']}/captures/{capture_id}/jobs").json()
    assert len(jobs) == 1  # only the original delivery, no replay


def test_a_foreign_hook_looks_exactly_like_a_missing_one(two_users) -> None:
    _, other, hook, capture_id = two_users

    foreign = other.get(f"/api/hooks/{hook['id']}")
    missing = other.get("/api/hooks/999999")

    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json()
    foreign_capture = other.get(f"/api/hooks/{hook['id']}/captures/{capture_id}")
    missing_capture = other.get("/api/hooks/999999/captures/1")
    assert foreign_capture.json() == missing_capture.json()


def test_lists_only_contain_the_users_own_data(two_users) -> None:
    owner, other, hook, _ = two_users
    mine = make_hook(other, name="others-hook")
    send(other, mine, json={"x": 1}, drain=False)

    assert [h["id"] for h in owner.get("/api/hooks").json()] == [hook["id"]]
    assert [h["id"] for h in other.get("/api/hooks").json()] == [mine["id"]]
    assert [c["hook_id"] for c in owner.get("/api/captures").json()] == [hook["id"]]
    assert [c["hook_id"] for c in other.get("/api/captures").json()] == [mine["id"]]
    assert {j["hook_id"] for j in owner.get("/api/jobs").json()} == {hook["id"]}
    assert {j["hook_id"] for j in other.get("/api/jobs").json()} == {mine["id"]}


def test_the_job_overview_cannot_be_pointed_at_another_users_hook(two_users) -> None:
    owner, other, hook, _ = two_users

    jobs = other.get("/api/jobs", params={"hook_id": hook["id"]})
    summary = other.get("/api/jobs/summary", params={"hook_id": hook["id"]})

    assert jobs.status_code == 200 and jobs.json() == []
    assert jobs.headers["x-total-count"] == "0"
    assert sum(summary.json().values()) == 0
    assert owner.get("/api/jobs", params={"hook_id": hook["id"]}).headers["x-total-count"] == "1"


def test_a_user_cannot_replay_or_see_attempts_of_a_foreign_capture(two_users, relay: Relay) -> None:
    owner, other, hook, capture_id = two_users
    delivered_before = len(relay.requests)

    response = other.post(f"/api/hooks/{hook['id']}/captures/{capture_id}/replay")
    relay.drain()

    assert response.status_code == 404
    assert len(relay.requests) == delivered_before  # nothing was sent again
    assert other.get(f"/api/hooks/{hook['id']}/captures/{capture_id}/deliveries").status_code == 404


def test_a_capture_id_of_another_hook_of_mine_is_still_404(api_client: TestClient, relay: Relay) -> None:
    first = make_hook(api_client)
    second = make_hook(api_client)
    capture_id = send(api_client, first, json={}).json()["capture_id"]

    assert api_client.get(f"/api/hooks/{second['id']}/captures/{capture_id}").status_code == 404


def test_an_owner_can_still_do_everything(two_users) -> None:
    owner, _, hook, capture_id = two_users
    base = f"/api/hooks/{hook['id']}"

    assert owner.get(base).status_code == 200
    assert owner.get(f"{base}/captures/{capture_id}").status_code == 200
    assert owner.patch(base, json={"name": "renamed"}).json()["name"] == "renamed"
    assert owner.post(f"{base}/captures/{capture_id}/replay").status_code == 202
    assert owner.delete(base).status_code == 204


def test_a_client_cannot_choose_the_owner_of_a_new_hook(api_client: TestClient, other_client: TestClient) -> None:
    response = api_client.post("/api/hooks", json={"user_id": other_client.user["id"], "name": "x"})

    assert response.status_code in (201, 422)
    if response.status_code == 201:
        assert "user_id" not in response.json()
        assert other_client.get("/api/hooks").json() == []


def test_hooks_responses_never_include_the_owner_or_secret_columns(api_client: TestClient) -> None:
    hook = make_hook(api_client)

    assert "user_id" not in hook
    assert "signing_secret_encrypted" not in hook


def test_deleting_a_user_deletes_their_hooks(api_client: TestClient, database_engine: Engine) -> None:
    make_hook(api_client)
    with Session(database_engine) as session:
        user = session.exec(select(User)).one()
        session.delete(user)
        session.commit()
        assert session.exec(select(Hook)).all() == []


# --------------------------------------------------------------------------
# Hooks that existed before accounts (no owner)
# --------------------------------------------------------------------------


def add_legacy_hook(engine: Engine, **fields: Any) -> Hook:
    with Session(engine) as session:
        hook = Hook(user_id=None, **fields)
        session.add(hook)
        session.commit()
        session.refresh(hook)
        session.expunge(hook)
        return hook


def test_an_ownerless_hook_is_invisible_to_every_user_but_still_captures(
    api_client: TestClient, database_engine: Engine
) -> None:
    legacy = add_legacy_hook(database_engine, name="old")

    assert api_client.get("/api/hooks").json() == []
    assert api_client.get(f"/api/hooks/{legacy.id}").status_code == 404
    assert api_client.delete(f"/api/hooks/{legacy.id}").status_code == 404
    # The public endpoint keeps working, so existing integrations do not break.
    assert api_client.post(f"/hook/{legacy.token}", json={"a": 1}).status_code == 200
    with Session(database_engine) as session:
        assert len(session.exec(select(Capture)).all()) == 1


def test_claiming_assigns_only_ownerless_hooks(
    api_client: TestClient, other_client: TestClient, database_engine: Engine
) -> None:
    legacy = add_legacy_hook(database_engine, name="old")
    owned = make_hook(other_client, name="theirs")

    with Session(database_engine) as session:
        assigned = claim(session, "OWNER@example.com")

    assert assigned == 1
    assert [h["id"] for h in api_client.get("/api/hooks").json()] == [legacy.id]
    assert [h["id"] for h in other_client.get("/api/hooks").json()] == [owned["id"]]  # not taken


def test_claiming_for_an_unknown_email_changes_nothing(
    api_client: TestClient, database_engine: Engine
) -> None:
    legacy = add_legacy_hook(database_engine)

    with Session(database_engine) as session:
        assert claim(session, "nobody@example.com") is None
        assert session.get(Hook, legacy.id).user_id is None


def test_claiming_twice_is_harmless(api_client: TestClient, database_engine: Engine) -> None:
    add_legacy_hook(database_engine)
    with Session(database_engine) as session:
        assert claim(session, OWNER) == 1
        assert claim(session, OWNER) == 0


OWNER = "owner@example.com"
