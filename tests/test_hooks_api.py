import logging
import re
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine
from sqlmodel import Session, func, select

from app.models import Capture, DeliveryAttempt, DeliveryJob, DeliveryJobStatus, DeliveryJobType, DeliveryStatus
from app.services import hook_service

HOOKS_URL = "/api/hooks"
BASE_URL = "http://hooks.test.example"
EXPECTED_FIELDS = {
    "id",
    "name",
    "token",
    "webhook_url",
    "relay_url",
    "is_active",
    "has_signing_secret",
    "signature_required",
    "created_at",
    "capture_count",
    "last_capture_at",
    "relay_status",
}


def create_hook(client: TestClient, **body: Any) -> dict[str, Any]:
    response = client.post(HOOKS_URL, json=body)
    assert response.status_code == 201, response.text
    return response.json()


# --------------------------------------------------------------------------
# Create
# --------------------------------------------------------------------------


def test_create_hook_with_all_fields(api_client: TestClient) -> None:
    response = api_client.post(
        HOOKS_URL,
        json={"name": "Stripe payments", "relay_url": "https://example.com/stripe"},
    )

    assert response.status_code == 201
    body = response.json()
    assert set(body) == EXPECTED_FIELDS
    assert body["name"] == "Stripe payments"
    assert body["relay_url"] == "https://example.com/stripe"
    assert body["is_active"] is True
    assert body["webhook_url"] == f"{BASE_URL}/hook/{body['token']}"
    assert body["created_at"]


def test_create_hook_with_empty_body_uses_defaults(api_client: TestClient) -> None:
    body = create_hook(api_client)

    assert body["name"] is None
    assert body["relay_url"] is None
    assert body["is_active"] is True


def test_create_hook_strips_whitespace_from_name(api_client: TestClient) -> None:
    assert create_hook(api_client, name="  My hook  ")["name"] == "My hook"


def test_relay_url_is_stored_exactly_as_sent(api_client: TestClient) -> None:
    url = "http://relay.example.com:9000/in?source=hooklens"

    assert create_hook(api_client, relay_url=url)["relay_url"] == url


def test_tokens_are_unique_and_url_safe(api_client: TestClient) -> None:
    tokens = [create_hook(api_client)["token"] for _ in range(20)]

    assert len(set(tokens)) == 20
    for token in tokens:
        assert len(token) >= 43  # token_urlsafe(32) is 43 characters
        assert re.fullmatch(r"[A-Za-z0-9_-]+", token)


def test_token_collision_is_retried_with_a_new_token(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    candidates: Iterator[str] = iter(["duplicate", "duplicate", "fresh-token"])
    monkeypatch.setattr(hook_service, "generate_token", lambda: next(candidates))

    first = create_hook(api_client)
    second = create_hook(api_client)  # first candidate collides, second succeeds

    assert first["token"] == "duplicate"
    assert second["token"] == "fresh-token"


def test_client_cannot_choose_the_token(api_client: TestClient) -> None:
    response = api_client.post(HOOKS_URL, json={"token": "my-own-token"})

    assert response.status_code == 422


def test_creating_a_hook_does_not_log_the_token(
    api_client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    token = create_hook(api_client)["token"]

    assert token not in caplog.text


# --------------------------------------------------------------------------
# List and pagination
# --------------------------------------------------------------------------


def test_list_hooks_is_empty_when_there_are_none(api_client: TestClient) -> None:
    response = api_client.get(HOOKS_URL)

    assert response.status_code == 200
    assert response.json() == []


def test_list_hooks_returns_newest_first_with_response_schema(
    api_client: TestClient,
) -> None:
    first = create_hook(api_client, name="first")
    second = create_hook(api_client, name="second")

    response = api_client.get(HOOKS_URL)

    assert response.status_code == 200
    body = response.json()
    assert [hook["id"] for hook in body] == [second["id"], first["id"]]
    assert all(set(hook) == EXPECTED_FIELDS for hook in body)


def test_pagination_with_skip_and_limit(api_client: TestClient) -> None:
    # Newest first, so the expected order is the reverse of creation order.
    ids = [create_hook(api_client)["id"] for _ in range(5)][::-1]

    def page(**params: int) -> list[int]:
        response = api_client.get(HOOKS_URL, params=params)
        assert response.status_code == 200
        return [hook["id"] for hook in response.json()]

    assert page(limit=2) == ids[0:2]
    assert page(skip=2, limit=2) == ids[2:4]
    assert page(skip=4, limit=2) == ids[4:5]
    assert page(skip=10) == []
    assert page() == ids  # defaults return everything for a small dataset


@pytest.mark.parametrize(
    "params",
    [{"skip": -1}, {"limit": 0}, {"limit": 101}, {"limit": "abc"}, {"skip": "x"}],
)
def test_invalid_pagination_parameters_are_rejected(
    api_client: TestClient, params: dict[str, Any]
) -> None:
    assert api_client.get(HOOKS_URL, params=params).status_code == 422


# --------------------------------------------------------------------------
# Get one
# --------------------------------------------------------------------------


def test_get_existing_hook(api_client: TestClient) -> None:
    created = create_hook(api_client, name="lookup", relay_url="https://example.com/x")

    response = api_client.get(f"{HOOKS_URL}/{created['id']}")

    assert response.status_code == 200
    assert response.json() == created


def test_get_nonexistent_hook_returns_404(api_client: TestClient) -> None:
    response = api_client.get(f"{HOOKS_URL}/999999")

    assert response.status_code == 404
    assert response.json() == {"detail": "Hook not found"}


@pytest.mark.parametrize("hook_id", ["0", "-5", "abc", "2147483648"])
def test_invalid_hook_id_is_rejected(api_client: TestClient, hook_id: str) -> None:
    assert api_client.get(f"{HOOKS_URL}/{hook_id}").status_code == 422


# --------------------------------------------------------------------------
# Update (PATCH)
# --------------------------------------------------------------------------


def test_update_all_fields(api_client: TestClient) -> None:
    created = create_hook(api_client, name="old", relay_url="https://example.com/old")

    response = api_client.patch(
        f"{HOOKS_URL}/{created['id']}",
        json={"name": "new", "relay_url": "https://example.com/new", "is_active": False},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "new"
    assert body["relay_url"] == "https://example.com/new"
    assert body["is_active"] is False
    # The change is persisted, not just echoed back.
    assert api_client.get(f"{HOOKS_URL}/{created['id']}").json() == body


def test_partial_update_changes_only_supplied_fields(api_client: TestClient) -> None:
    created = create_hook(api_client, name="keep me", relay_url="https://example.com/keep")

    response = api_client.patch(f"{HOOKS_URL}/{created['id']}", json={"is_active": False})

    assert response.status_code == 200
    body = response.json()
    assert body["is_active"] is False
    assert body["name"] == "keep me"
    assert body["relay_url"] == "https://example.com/keep"
    assert body["token"] == created["token"]
    assert body["created_at"] == created["created_at"]


def test_patch_with_null_clears_optional_fields(api_client: TestClient) -> None:
    created = create_hook(api_client, name="keep", relay_url="https://example.com/x")

    body = api_client.patch(
        f"{HOOKS_URL}/{created['id']}", json={"relay_url": None}
    ).json()

    assert body["relay_url"] is None
    assert body["name"] == "keep"


def test_patch_with_empty_body_changes_nothing(api_client: TestClient) -> None:
    created = create_hook(api_client, name="same")

    response = api_client.patch(f"{HOOKS_URL}/{created['id']}", json={})

    assert response.status_code == 200
    assert response.json() == created


def test_patch_nonexistent_hook_returns_404(api_client: TestClient) -> None:
    response = api_client.patch(f"{HOOKS_URL}/999999", json={"name": "x"})

    assert response.status_code == 404
    assert response.json() == {"detail": "Hook not found"}


@pytest.mark.parametrize(
    "body",
    [
        {"token": "hacked"},  # token is immutable
        {"id": 5},
        {"created_at": "2020-01-01T00:00:00Z"},
        {"is_active": None},  # cannot be null
        {"is_active": "maybe"},
        {"name": ""},
        {"relay_url": "ftp://example.com"},
    ],
)
def test_invalid_patch_bodies_are_rejected_and_change_nothing(
    api_client: TestClient, body: dict[str, Any]
) -> None:
    created = create_hook(api_client, name="stable")

    response = api_client.patch(f"{HOOKS_URL}/{created['id']}", json=body)

    assert response.status_code == 422
    assert api_client.get(f"{HOOKS_URL}/{created['id']}").json() == created


# --------------------------------------------------------------------------
# Delete
# --------------------------------------------------------------------------


def test_delete_hook(api_client: TestClient) -> None:
    keep = create_hook(api_client, name="keep")
    doomed = create_hook(api_client, name="doomed")

    response = api_client.delete(f"{HOOKS_URL}/{doomed['id']}")

    assert response.status_code == 204
    assert response.content == b""
    assert api_client.get(f"{HOOKS_URL}/{doomed['id']}").status_code == 404
    assert [hook["id"] for hook in api_client.get(HOOKS_URL).json()] == [keep["id"]]


def test_delete_nonexistent_hook_returns_404(api_client: TestClient) -> None:
    response = api_client.delete(f"{HOOKS_URL}/999999")

    assert response.status_code == 404
    assert response.json() == {"detail": "Hook not found"}


def test_deleting_a_hook_deletes_its_captures_and_attempts(
    api_client: TestClient, db_session: Session, database_engine: Engine
) -> None:
    doomed = create_hook(api_client)
    survivor = create_hook(api_client)
    for hook in (doomed, survivor):
        capture = Capture(hook_id=hook["id"], method="POST", path="/h/x", body=b"{}")
        db_session.add(capture)
        db_session.flush()
        job = DeliveryJob(
            capture_id=capture.id,
            job_type=DeliveryJobType.INITIAL_DELIVERY,
            status=DeliveryJobStatus.PENDING,
            destination_url="https://relay.example.com/in",
            max_attempts=5,
        )
        db_session.add(job)
        db_session.flush()
        db_session.add(
            DeliveryAttempt(
                capture_id=capture.id,
                job_id=job.id,
                attempt_number=1,
                status=DeliveryStatus.PENDING,
                destination_url="https://relay.example.com/in",
            )
        )
    db_session.commit()

    assert api_client.delete(f"{HOOKS_URL}/{doomed['id']}").status_code == 204

    with Session(database_engine) as check_session:
        captures = check_session.exec(select(Capture)).all()
        attempts_count = check_session.exec(
            select(func.count()).select_from(DeliveryAttempt)
        ).one()
    # Only the surviving hook's data remains.
    assert [capture.hook_id for capture in captures] == [survivor["id"]]
    assert attempts_count == 1


# --------------------------------------------------------------------------
# Validation: relay URLs and request bodies
# --------------------------------------------------------------------------

INVALID_RELAY_URLS = [
    "not-a-url",
    "example.com/hook",
    "",
    "   ",
    "http://",
    "ftp://example.com/hook",
    "file:///etc/passwd",
    "javascript:alert(1)",
    "https://example.com/" + "a" * 2048,  # longer than the 2048 limit
]


@pytest.mark.parametrize("relay_url", INVALID_RELAY_URLS)
def test_create_rejects_invalid_relay_urls(
    api_client: TestClient, relay_url: str
) -> None:
    response = api_client.post(HOOKS_URL, json={"relay_url": relay_url})

    assert response.status_code == 422
    assert api_client.get(HOOKS_URL).json() == []  # nothing was stored


@pytest.mark.parametrize("relay_url", INVALID_RELAY_URLS)
def test_update_rejects_invalid_relay_urls(
    api_client: TestClient, relay_url: str
) -> None:
    created = create_hook(api_client, relay_url="https://example.com/ok")

    response = api_client.patch(f"{HOOKS_URL}/{created['id']}", json={"relay_url": relay_url})

    assert response.status_code == 422
    assert api_client.get(f"{HOOKS_URL}/{created['id']}").json() == created


@pytest.mark.parametrize(
    "relay_url",
    ["http://relay.example.com:9000/in", "https://example.com/a/b?x=1&y=2", "HTTP://EXAMPLE.COM"],
)
def test_create_accepts_http_and_https_urls(
    api_client: TestClient, relay_url: str
) -> None:
    assert create_hook(api_client, relay_url=relay_url)["relay_url"] == relay_url


@pytest.mark.parametrize(
    "body",
    [
        {"name": ""},
        {"name": "   "},
        {"name": "x" * 101},
        {"name": 123},
        {"name": ["a"]},
        {"relay_url": 123},
        {"unknown_field": "value"},
        {"is_active": False},  # not accepted on create; hooks start active
    ],
)
def test_create_rejects_invalid_bodies(
    api_client: TestClient, body: dict[str, Any]
) -> None:
    assert api_client.post(HOOKS_URL, json=body).status_code == 422


def test_create_rejects_malformed_json(api_client: TestClient) -> None:
    response = api_client.post(
        HOOKS_URL, content="{not json", headers={"Content-Type": "application/json"}
    )

    assert response.status_code == 422


def test_create_accepts_name_at_the_length_limit(api_client: TestClient) -> None:
    assert create_hook(api_client, name="x" * 100)["name"] == "x" * 100


# --------------------------------------------------------------------------
# Webhook URL building (no database needed)
# --------------------------------------------------------------------------


def test_build_webhook_url_handles_trailing_slash() -> None:
    assert (
        hook_service.build_webhook_url("https://hooks.example.com/", "abc")
        == "https://hooks.example.com/hook/abc"
    )
