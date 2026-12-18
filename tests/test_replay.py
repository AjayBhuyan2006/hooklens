"""Phase 6: replaying captured requests.

No test here touches the network (see tests/relay_support.py): the destination
is a mocked httpx transport, so "the original sender is not contacted" is
checked by looking at every request the mock received.
"""

import logging
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine
from sqlmodel import Session, func, select

from app.models import Capture, DeliveryAttempt, DeliveryJob, DeliveryKind, DeliveryStatus
from tests.relay_support import (
    HOOKS_URL,
    RELAY_URL,
    SECRET_VALUE,
    Relay,
    deliveries,
    drain_active,
    make_hook,
    send,
    stored_capture,
)

ATTEMPT_FIELDS = {
    "id", "capture_id", "job_id", "job_attempt", "attempt_number", "kind", "status", "destination_url",
    "response_status_code", "response_preview", "error_message", "attempted_at",
    "started_at", "completed_at", "duration_ms",
}  # fmt: skip


def replay_url(hook: dict[str, Any], capture_id: int) -> str:
    return f"{HOOKS_URL}/{hook['id']}/captures/{capture_id}/replay"


def capture_one(client: TestClient, hook: dict[str, Any], **kwargs: Any) -> int:
    response = send(client, hook, **kwargs)
    assert response.status_code == 200, response.text
    return response.json()["capture_id"]


def replay(client: TestClient, hook: dict[str, Any], capture_id: int, **kwargs: Any):
    """Press Replay, then let the worker process the job it queued."""
    response = client.post(replay_url(hook, capture_id), **kwargs)
    drain_active()
    return response


def count(engine: Engine, model: type) -> int:
    with Session(engine) as session:
        return session.exec(select(func.count()).select_from(model)).one()


# --------------------------------------------------------------------------
# Success and failure
# --------------------------------------------------------------------------


def test_replay_resends_the_saved_request_and_records_a_replay_attempt(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(api_client, hook, json={"event": "paid"})
    assert len(relay.requests) == 1

    response = replay(api_client, hook, capture_id)

    assert response.status_code == 202
    queued = response.json()
    assert queued["job_type"] == "replay"
    assert queued["status"] == "pending"  # the response is sent before the worker runs
    assert queued["attempts"] == []
    assert queued["destination_url"] == RELAY_URL

    assert len(relay.requests) == 2
    first, second = relay.requests
    assert (second.method, str(second.url), second.content) == (first.method, str(first.url), first.content)

    initial, replayed = deliveries(api_client, hook, capture_id)
    assert (initial["kind"], initial["status"]) == ("initial", "success")
    assert (replayed["kind"], replayed["status"]) == ("replay", "success")
    assert replayed["response_status_code"] == 200
    assert replayed["completed_at"] is not None
    assert replayed["duration_ms"] is not None


def test_the_original_sender_is_never_contacted(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(api_client, hook, json={"a": 1})
    replay(api_client, hook, capture_id)
    # Every request the mock received went to the configured destination.
    assert {request.url.host for request in relay.requests} == {"relay.example.com"}


def test_a_failed_replay_is_recorded_and_the_original_attempt_is_untouched(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(api_client, hook, json={"a": 1})
    original_before = deliveries(api_client, hook, capture_id)[0]
    relay.handler = lambda request: httpx.Response(500, text="boom")

    response = replay(api_client, hook, capture_id)

    assert response.status_code == 202  # accepted: the outcome is reported afterwards
    original, replayed = deliveries(api_client, hook, capture_id)
    assert original == original_before
    assert original["status"] == "success"
    assert replayed["kind"] == "replay"
    assert replayed["status"] == "failed"
    assert replayed["response_status_code"] == 500
    assert replayed["response_preview"] == "boom"
    assert "HTTP 500" in replayed["error_message"]


@pytest.mark.parametrize(
    "error,fragment",
    [
        (httpx.ConnectError("secret-host:1234 refused"), "Could not connect"),
        (httpx.ReadTimeout("timed out"), "did not respond within"),
    ],
)
def test_replay_connection_errors_and_timeouts_are_recorded(
    api_client: TestClient, relay: Relay, error: Exception, fragment: str
) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(api_client, hook, json={"a": 1})

    def fail(request: httpx.Request) -> httpx.Response:
        raise error

    relay.handler = fail
    replay(api_client, hook, capture_id)

    replayed = deliveries(api_client, hook, capture_id)[1]
    assert replayed["status"] == "failed"
    assert replayed["response_status_code"] is None
    assert fragment in replayed["error_message"]
    assert "secret-host" not in replayed["error_message"]


def test_replay_does_not_create_another_capture_and_keeps_the_capture(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(api_client, hook, json={"a": 1})
    relay.handler = lambda request: httpx.Response(503)

    replay(api_client, hook, capture_id)
    replay(api_client, hook, capture_id)

    assert count(database_engine, Capture) == 1
    assert api_client.get(f"{HOOKS_URL}/{hook['id']}/captures/{capture_id}").status_code == 200


# --------------------------------------------------------------------------
# Not found, wrong hook, hook state
# --------------------------------------------------------------------------


def test_replay_of_an_unknown_hook_is_404(api_client: TestClient, relay: Relay) -> None:
    response = api_client.post(f"{HOOKS_URL}/9999/captures/1/replay")
    assert response.status_code == 404
    assert response.json() == {"detail": "Hook not found"}
    assert api_client.get(f"{HOOKS_URL}/9999/captures/1/replay").status_code == 404
    assert relay.requests == []


def test_replay_of_an_unknown_capture_is_404(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    response = api_client.post(replay_url(hook, 9999))
    assert response.status_code == 404
    assert response.json() == {"detail": "Capture not found"}
    assert api_client.get(replay_url(hook, 9999)).status_code == 404
    assert relay.requests == []


def test_a_capture_cannot_be_replayed_through_another_hook(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    owner = make_hook(api_client)
    other = make_hook(api_client, relay_url="https://other.example.com/in")
    capture_id = capture_one(api_client, owner, json={"a": 1})
    relay.requests.clear()

    response = replay(api_client, other, capture_id)

    assert response.status_code == 404
    assert api_client.get(replay_url(other, capture_id)).status_code == 404
    assert relay.requests == []
    assert count(database_engine, DeliveryAttempt) == 1  # only the original one


def test_an_inactive_hook_cannot_replay(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(api_client, hook, json={"a": 1})
    api_client.patch(f"{HOOKS_URL}/{hook['id']}", json={"is_active": False})
    relay.requests.clear()

    response = replay(api_client, hook, capture_id)

    assert response.status_code == 409
    assert response.json()["code"] == "hook_inactive"
    assert "inactive" in response.json()["detail"]
    assert relay.requests == []
    assert len(deliveries(api_client, hook, capture_id)) == 1
    preview = api_client.get(replay_url(hook, capture_id)).json()
    assert preview["can_replay"] is False
    assert preview["blocked_reason"] == response.json()["detail"]


def test_a_hook_without_a_relay_url_cannot_replay(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client, relay_url=None)
    capture_id = capture_one(api_client, hook, json={"a": 1})

    response = replay(api_client, hook, capture_id)

    assert response.status_code == 409
    assert response.json()["code"] == "no_relay_url"
    assert relay.requests == []
    assert deliveries(api_client, hook, capture_id) == []


def test_removing_the_relay_url_later_blocks_replay(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(api_client, hook, json={"a": 1})
    api_client.patch(f"{HOOKS_URL}/{hook['id']}", json={"relay_url": None})

    assert replay(api_client, hook, capture_id).status_code == 409


def test_replay_goes_to_the_current_relay_url_and_history_keeps_the_old_one(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(api_client, hook, json={"a": 1})
    api_client.patch(f"{HOOKS_URL}/{hook['id']}", json={"relay_url": "https://new.example.com/in"})

    replay(api_client, hook, capture_id)

    assert relay.requests[-1].url.host == "new.example.com"
    initial, replayed = deliveries(api_client, hook, capture_id)
    assert initial["destination_url"] == RELAY_URL
    assert replayed["destination_url"] == "https://new.example.com/in"


def test_a_destination_that_is_no_longer_allowed_blocks_replay(
    api_client: TestClient, relay: Relay
) -> None:
    relay.configure(relay_allow_private_destinations=True)
    hook = make_hook(api_client, relay_url="http://127.0.0.1:9000/in")
    capture_id = capture_one(api_client, hook, json={"a": 1})
    relay.configure(relay_allow_private_destinations=False)
    relay.requests.clear()

    response = replay(api_client, hook, capture_id)

    assert response.status_code == 409
    assert response.json()["code"] == "destination_not_allowed"
    assert relay.requests == []


def test_replay_is_refused_while_a_delivery_job_is_still_waiting(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(api_client, hook, json={"a": 1})
    first = api_client.post(replay_url(hook, capture_id))  # queued, no worker has run
    assert first.status_code == 202
    relay.requests.clear()

    response = api_client.post(replay_url(hook, capture_id))  # no worker pass in between

    assert response.status_code == 409
    assert response.json()["code"] == "delivery_in_progress"
    assert relay.requests == []
    assert len(deliveries(api_client, hook, capture_id)) == 1  # only the original attempt


def test_replay_is_allowed_again_once_the_job_has_finished(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(api_client, hook, json={"a": 1})
    api_client.post(replay_url(hook, capture_id))
    drain_active()

    assert replay(api_client, hook, capture_id).status_code == 202


# --------------------------------------------------------------------------
# Rebuilding the request
# --------------------------------------------------------------------------


def test_binary_bodies_are_replayed_byte_for_byte(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    body = bytes(range(256)) + b"\x00\xff\xfe"
    capture_id = capture_one(
        api_client, hook, content=body, headers={"Content-Type": "application/octet-stream"}
    )

    replay(api_client, hook, capture_id)

    assert relay.requests[-1].content == body
    assert relay.requests[-1].headers["content-length"] == str(len(body))


def test_a_raw_non_json_body_is_not_reformatted(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    raw = b'{ "b" : 1,   "a":2 }\n'  # odd spacing and key order must survive
    capture_id = capture_one(api_client, hook, content=raw, headers={"Content-Type": "application/json"})

    replay(api_client, hook, capture_id)

    assert relay.requests[-1].content == raw


def test_an_empty_body_is_replayed_empty(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(api_client, hook, method="GET")

    replay(api_client, hook, capture_id)

    assert relay.requests[-1].method == "GET"
    assert relay.requests[-1].content == b""
    assert deliveries(api_client, hook, capture_id)[1]["status"] == "success"


@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE"])
def test_the_original_method_is_replayed(
    api_client: TestClient, relay: Relay, method: str
) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(api_client, hook, method=method, content=b"x")

    replay(api_client, hook, capture_id)

    assert relay.requests[-1].method == method


def test_query_parameters_are_sent_once_each(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(api_client, hook, params=[("a", "1"), ("a", "2"), ("b", "")], json={})

    replay(api_client, hook, capture_id)

    first, second = relay.requests
    assert sorted(parse_qsl(urlsplit(str(second.url)).query, keep_blank_values=True)) == [
        ("a", "1"),
        ("a", "2"),
        ("b", ""),
    ]
    assert str(second.url) == str(first.url)  # exactly what the first delivery sent


def test_the_hook_token_never_reaches_the_destination(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(api_client, hook, json={"a": 1})

    replay(api_client, hook, capture_id)

    assert hook["token"] not in str(relay.requests[-1].url)
    assert relay.requests[-1].url.path == "/inbound"  # the relay URL's own path


def test_stale_connection_headers_are_not_replayed(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(
        api_client,
        hook,
        content=b"hello",
        headers={
            "Connection": "keep-alive, X-Hop",
            "X-Hop": "1",
            "Keep-Alive": "timeout=5",
            "Upgrade": "websocket",
            "X-Keep": "yes",
        },
    )

    replay(api_client, hook, capture_id)

    sent = relay.requests[-1].headers
    assert sent["host"] == "relay.example.com"  # not the HookLens host
    assert sent["content-length"] == "5"
    assert sent["x-keep"] == "yes"
    # httpx adds its own "connection: keep-alive"; the ORIGINAL value (which
    # named X-Hop as hop-by-hop) must not have been copied.
    assert sent.get("connection") != "keep-alive, X-Hop"
    for name in ("x-hop", "keep-alive", "upgrade"):
        assert name not in sent


def test_non_ascii_header_values_survive_the_round_trip(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(
        api_client, hook, content=b"x", headers=[(b"x-name", b"caf\xe9"), (b"content-type", b"text/plain")]
    )

    replay(api_client, hook, capture_id)

    assert [attempt["status"] for attempt in deliveries(api_client, hook, capture_id)] == ["success", "success"]
    # The replay sends exactly the bytes the first delivery sent (and the
    # original sender sent), whatever they are.
    first, second = (dict(request.headers.raw)[b"x-name"] for request in relay.requests)
    assert first == second
    assert not first.isascii()


# --------------------------------------------------------------------------
# Sensitive headers
# --------------------------------------------------------------------------


def test_stored_secrets_are_sent_again_but_never_shown(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(api_client, hook, json={"a": 1}, headers={"Authorization": SECRET_VALUE})
    assert relay.requests[-1].headers["authorization"] == SECRET_VALUE

    preview = api_client.get(replay_url(hook, capture_id)).json()
    assert preview["stored_secret_headers"] == ["authorization"]
    assert preview["unavailable_headers"] == []

    queued = replay(api_client, hook, capture_id)

    assert relay.requests[-1].headers["authorization"] == SECRET_VALUE
    # ...and the secret is in none of the API responses:
    texts = [
        queued.text,
        str(preview),
        str(deliveries(api_client, hook, capture_id)),
        api_client.get(f"{HOOKS_URL}/{hook['id']}/captures/{capture_id}").text,
    ]
    assert not any(SECRET_VALUE in text or "s3cr3t" in text for text in texts)
    assert "relay_secrets" not in "".join(texts)


def test_without_stored_secrets_the_header_is_reported_unavailable_and_not_faked(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    relay.configure(relay_secret_key=None)  # nothing can be kept encrypted
    hook = make_hook(api_client)
    capture_id = capture_one(
        api_client,
        hook,
        json={"a": 1},
        headers={"Authorization": SECRET_VALUE, "X-Api-Key": "k-123", "X-Id": "42"},
    )
    assert stored_capture(database_engine, capture_id).relay_secrets is None

    preview = api_client.get(replay_url(hook, capture_id)).json()
    assert preview["can_replay"] is True
    assert preview["unavailable_headers"] == ["authorization", "x-api-key"]
    assert preview["stored_secret_headers"] == []

    replay(api_client, hook, capture_id)

    sent = relay.requests[-1].headers
    assert "authorization" not in sent and "x-api-key" not in sent
    assert "[REDACTED]" not in str(relay.requests[-1].headers.raw)  # no fake value either
    assert sent["x-id"] == "42"
    assert deliveries(api_client, hook, capture_id)[1]["status"] == "success"


def test_a_capture_taken_while_the_hook_had_no_relay_has_no_secrets(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client, relay_url=None)
    capture_id = capture_one(api_client, hook, headers={"Authorization": SECRET_VALUE})
    api_client.patch(f"{HOOKS_URL}/{hook['id']}", json={"relay_url": RELAY_URL})

    preview = api_client.get(replay_url(hook, capture_id)).json()
    assert preview["unavailable_headers"] == ["authorization"]

    replay(api_client, hook, capture_id)
    assert "authorization" not in relay.requests[-1].headers


def test_a_rotated_key_makes_secrets_unavailable_but_replay_still_works(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(api_client, hook, json={"a": 1}, headers={"Authorization": SECRET_VALUE})
    from cryptography.fernet import Fernet

    relay.configure(relay_secret_key=Fernet.generate_key().decode())

    preview = api_client.get(replay_url(hook, capture_id)).json()
    assert preview["unavailable_headers"] == ["authorization"]
    replay(api_client, hook, capture_id)
    assert "authorization" not in relay.requests[-1].headers
    assert deliveries(api_client, hook, capture_id)[1]["status"] == "success"


def test_a_header_override_is_sent_and_then_wiped_from_the_database(
    api_client: TestClient, relay: Relay, database_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(api_client, hook, json={"a": 1}, headers={"Authorization": SECRET_VALUE})
    fresh = "Bearer brand-new-token-777"

    with caplog.at_level(logging.DEBUG):
        response = api_client.post(
            replay_url(hook, capture_id), json={"header_overrides": {"Authorization": fresh}}
        )
        # While the job waits, the value is stored only encrypted.
        with Session(database_engine) as session:
            waiting = session.exec(select(DeliveryJob).where(DeliveryJob.job_type == "replay")).one()
            assert waiting.encrypted_overrides and fresh not in waiting.encrypted_overrides
        drain_active()

    assert response.status_code == 202
    assert relay.requests[-1].headers["authorization"] == fresh
    # not in any response, log record or database column:
    assert fresh not in response.text
    assert fresh not in str(deliveries(api_client, hook, capture_id))
    assert fresh not in caplog.text
    with Session(database_engine) as session:
        for attempt in session.exec(select(DeliveryAttempt)).all():
            assert fresh not in str(attempt.model_dump())
        for job in session.exec(select(DeliveryJob)).all():
            assert job.encrypted_overrides is None  # wiped once the job finished
    assert fresh not in str(stored_capture(database_engine, capture_id).headers)

    # The next replay does not remember it.
    replay(api_client, hook, capture_id)
    assert relay.requests[-1].headers["authorization"] == SECRET_VALUE


def test_overrides_need_an_encryption_key(api_client: TestClient, relay: Relay) -> None:
    relay.configure(relay_secret_key=None)
    hook = make_hook(api_client)
    capture_id = capture_one(api_client, hook, json={"a": 1})
    relay.requests.clear()

    response = replay(api_client, hook, capture_id, json={"header_overrides": {"X-Id": "1"}})

    assert response.status_code == 422
    assert relay.requests == []


def test_an_override_replaces_a_stored_secret_and_a_normal_header(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(
        api_client, hook, json={"a": 1}, headers={"Authorization": SECRET_VALUE, "X-Id": "42"}
    )

    replay(
        api_client,
        hook,
        capture_id,
        json={"header_overrides": {"authorization": "Bearer other", "X-ID": "43"}},
    )

    sent = relay.requests[-1].headers
    assert sent.get_list("authorization") == ["Bearer other"]
    assert sent.get_list("x-id") == ["43"]


@pytest.mark.parametrize(
    "overrides,header",
    [
        ({"Host": "evil.example.com"}, "host"),
        ({"Content-Length": "5"}, "content-length"),
        ({"Transfer-Encoding": "chunked"}, "transfer-encoding"),
        ({"Bad Name": "x"}, "Bad Name"),
        ({"": "x"}, None),
        ({"X-Ok": ""}, "x-ok"),
        ({"X-Ok": "line1\r\nInjected: yes"}, "x-ok"),
        ({"X-Ok": "café"}, "x-ok"),
        ({"X-Ok": "a" * 5000}, "x-ok"),
        ({"X-A": "1", "x-a": "2"}, "x-a"),
    ],
)
def test_unsafe_header_overrides_are_rejected_without_echoing_the_value(
    api_client: TestClient, relay: Relay, overrides: dict[str, str], header: str | None
) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(api_client, hook, json={"a": 1})
    relay.requests.clear()

    response = replay(api_client, hook, capture_id, json={"header_overrides": overrides})

    assert response.status_code == 422
    error = response.json()["detail"][0]
    assert error["loc"][:2] == ["body", "header_overrides"]
    assert "input" not in error
    for value in overrides.values():
        if len(value) > 3:
            assert value not in response.text
    assert relay.requests == []
    assert len(deliveries(api_client, hook, capture_id)) == 1


def test_too_many_overrides_are_rejected(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(api_client, hook, json={"a": 1})
    many = {f"x-h{i}": "v" for i in range(21)}
    assert replay(api_client, hook, capture_id, json={"header_overrides": many}).status_code == 422


def test_a_malformed_replay_body_does_not_echo_what_was_sent(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(api_client, hook, json={"a": 1})

    response = replay(
        api_client, hook, capture_id, json={"header_overrides": {"authorization": 12345678}, "extra": "tok-999"}
    )

    assert response.status_code == 422
    assert "12345678" not in response.text and "tok-999" not in response.text


# --------------------------------------------------------------------------
# History
# --------------------------------------------------------------------------


def test_every_replay_adds_its_own_attempt(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(api_client, hook, json={"a": 1})

    ids = [replay(api_client, hook, capture_id).json()["id"] for _ in range(3)]

    history = deliveries(api_client, hook, capture_id)
    assert [a["attempt_number"] for a in history] == [1, 2, 3, 4]
    assert [a["kind"] for a in history] == ["initial", "replay", "replay", "replay"]
    assert [a["id"] for a in history[1:]] == ids
    assert len({a["id"] for a in history}) == 4
    assert all(a["status"] == "success" for a in history)
    assert len(relay.requests) == 4


def test_history_mixes_failed_and_successful_replays_in_order(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client)
    relay.handler = lambda request: httpx.Response(502)
    capture_id = capture_one(api_client, hook, json={"a": 1})
    replay(api_client, hook, capture_id)
    relay.handler = lambda request: httpx.Response(200)
    replay(api_client, hook, capture_id)

    history = deliveries(api_client, hook, capture_id)
    assert [(a["kind"], a["status"]) for a in history] == [
        ("initial", "failed"),
        ("replay", "failed"),
        ("replay", "success"),
    ]


def test_the_capture_list_shows_the_latest_attempt_status(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(api_client, hook, json={"a": 1})
    relay.handler = lambda request: httpx.Response(500)
    replay(api_client, hook, capture_id)

    listing = api_client.get(f"{HOOKS_URL}/{hook['id']}/captures").json()
    assert listing[0]["delivery_status"] == "failed"


def test_existing_attempts_are_initial_after_the_migration(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(api_client, hook, json={"a": 1})
    with Session(database_engine) as session:
        attempt = session.exec(select(DeliveryAttempt)).one()
        assert attempt.kind == DeliveryKind.INITIAL
        assert attempt.status == DeliveryStatus.SUCCESS
    assert deliveries(api_client, hook, capture_id)[0]["kind"] == "initial"


def test_the_preview_describes_the_replay_without_sending_anything(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    hook = make_hook(api_client)
    capture_id = capture_one(api_client, hook, method="PUT", json={"a": 1})
    relay.requests.clear()

    preview = api_client.get(replay_url(hook, capture_id)).json()

    assert preview == {
        "can_replay": True,
        "blocked_reason": None,
        "destination_url": RELAY_URL,
        "method": "PUT",
        "can_override_headers": True,
        "stored_secret_headers": [],
        "unavailable_headers": [],
    }
    assert relay.requests == []
    assert count(database_engine, DeliveryAttempt) == 1
