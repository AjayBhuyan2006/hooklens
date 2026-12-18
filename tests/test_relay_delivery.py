"""Phase 5: forwarding captured requests to a relay URL.

No test here touches the network (see tests/relay_support.py).
"""

import logging
import socket
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from app.models import DeliveryAttempt, DeliveryJob, DeliveryStatus, Hook
from app.services import delivery_service
from tests.relay_support import (
    HOOKS_URL,
    RELAY_URL,
    SECRET_VALUE,
    Relay,
    deliveries,
    jobs,
    make_hook,
    only_attempt,
    send,
    stored_capture,
)

# --------------------------------------------------------------------------
# No relay URL
# --------------------------------------------------------------------------


def test_capture_without_relay_url_is_kept_and_nothing_is_forwarded(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client, relay_url=None)

    response = send(api_client, hook, json={"a": 1})

    assert response.status_code == 200
    assert relay.requests == []
    capture_id = response.json()["capture_id"]
    assert deliveries(api_client, hook, capture_id) == []
    detail = api_client.get(f"{HOOKS_URL}/{hook['id']}/captures/{capture_id}").json()
    assert detail["delivery_status"] is None


def test_no_secrets_are_stored_when_there_is_no_relay(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    hook = make_hook(api_client, relay_url=None)

    response = send(api_client, hook, headers={"Authorization": SECRET_VALUE})

    assert stored_capture(database_engine, response.json()["capture_id"]).relay_secrets is None


# --------------------------------------------------------------------------
# Successful forwarding
# --------------------------------------------------------------------------


def test_successful_forwarding_records_a_delivery_attempt(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client)
    relay.handler = lambda request: httpx.Response(201, text='{"stored": true}')

    response = send(api_client, hook, json={"event": "paid"})

    assert response.status_code == 200
    assert response.json()["message"] == "Webhook captured successfully"
    assert len(relay.requests) == 1
    attempt = only_attempt(api_client, hook, response)
    assert attempt["status"] == "success"
    assert attempt["attempt_number"] == 1
    assert attempt["destination_url"] == RELAY_URL
    assert attempt["response_status_code"] == 201
    assert attempt["response_preview"] == '{"stored": true}'
    assert attempt["error_message"] is None
    assert attempt["attempted_at"] and attempt["started_at"] and attempt["completed_at"]
    assert attempt["duration_ms"] >= 0
    assert attempt["completed_at"] >= attempt["started_at"]


def test_delivery_status_is_visible_on_the_capture_endpoints(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client)
    ok = send(api_client, hook, json={"n": 1}).json()["capture_id"]
    relay.handler = lambda request: httpx.Response(500)
    bad = send(api_client, hook, json={"n": 2}).json()["capture_id"]

    rows = {row["id"]: row for row in api_client.get(f"{HOOKS_URL}/{hook['id']}/captures").json()}
    recent = {row["id"]: row for row in api_client.get("/api/captures").json()}
    detail = api_client.get(f"{HOOKS_URL}/{hook['id']}/captures/{bad}").json()

    assert rows[ok]["delivery_status"] == "success"
    assert rows[bad]["delivery_status"] == "failed"
    assert recent[ok]["delivery_status"] == "success"
    assert detail["delivery_status"] == "failed"


# --------------------------------------------------------------------------
# Destination failures: the capture is always kept
# --------------------------------------------------------------------------


@pytest.mark.parametrize("status_code", [400, 404, 500, 503])
def test_destination_http_errors_are_recorded_and_the_capture_is_kept(
    api_client: TestClient, relay: Relay, database_engine: Engine, status_code: int
) -> None:
    hook = make_hook(api_client)
    relay.handler = lambda request: httpx.Response(status_code, text="nope, bad request")

    response = send(api_client, hook, content=b"payload")

    # The sender is told the capture worked, whatever the destination said.
    assert response.status_code == 200
    assert response.json()["message"] == "Webhook captured successfully"
    attempt = only_attempt(api_client, hook, response)
    assert attempt["status"] == "failed"
    assert attempt["response_status_code"] == status_code
    assert attempt["response_preview"] == "nope, bad request"
    assert str(status_code) in attempt["error_message"]
    assert stored_capture(database_engine, response.json()["capture_id"]).body == b"payload"


def test_connection_failure_is_recorded_without_leaking_details(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    hook = make_hook(api_client)

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"[Errno 111] refused for {request.url} password=hunter2")

    relay.handler = refuse

    response = send(api_client, hook, content=b"keep me")

    assert response.status_code == 200
    attempt = only_attempt(api_client, hook, response)
    assert attempt["status"] == "failed"
    assert attempt["response_status_code"] is None
    assert "Could not connect" in attempt["error_message"]
    assert "hunter2" not in attempt["error_message"]
    assert "relay.example.com" not in attempt["error_message"]
    assert attempt["duration_ms"] is not None
    assert stored_capture(database_engine, response.json()["capture_id"]).body == b"keep me"


@pytest.mark.parametrize("error", [httpx.ConnectTimeout("t"), httpx.ReadTimeout("t")])
def test_timeouts_are_recorded(api_client: TestClient, relay: Relay, error: Exception) -> None:
    hook = make_hook(api_client)
    relay.configure(relay_timeout_seconds=3)

    def slow(request: httpx.Request) -> httpx.Response:
        raise error

    relay.handler = slow

    response = send(api_client, hook, json={})

    assert response.status_code == 200
    attempt = only_attempt(api_client, hook, response)
    assert attempt["status"] == "failed"
    assert "3 seconds" in attempt["error_message"]


def test_the_configured_timeout_is_passed_to_the_http_client(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client)
    relay.configure(relay_timeout_seconds=4.5)
    seen: list[Any] = []

    def look(request: httpx.Request) -> httpx.Response:
        seen.append(request.extensions["timeout"])
        return httpx.Response(200)

    relay.handler = look
    send(api_client, hook, json={})

    assert seen == [{"connect": 4.5, "read": 4.5, "write": 4.5, "pool": 4.5}]


def test_unexpected_errors_are_recorded_not_raised(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)

    def explode(request: httpx.Request) -> httpx.Response:
        raise RuntimeError("internal detail with /srv/secret/path")

    relay.handler = explode

    response = send(api_client, hook, json={})

    assert response.status_code == 200
    attempt = only_attempt(api_client, hook, response)
    assert attempt["status"] == "failed"
    assert "secret/path" not in attempt["error_message"]


def test_redirects_are_reported_and_never_followed(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    relay.handler = lambda request: httpx.Response(
        302, headers={"Location": "https://other.example.com/steal"}
    )

    response = send(api_client, hook, json={})

    assert len(relay.requests) == 1  # the Location address was not contacted
    attempt = only_attempt(api_client, hook, response)
    assert attempt["status"] == "failed"
    assert attempt["response_status_code"] == 302
    assert "redirect" in attempt["error_message"].lower()


# --------------------------------------------------------------------------
# What is forwarded
# --------------------------------------------------------------------------


@pytest.mark.parametrize("method", ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"])
def test_every_supported_method_is_forwarded_unchanged(
    api_client: TestClient, relay: Relay, method: str
) -> None:
    hook = make_hook(api_client)

    response = send(api_client, hook, method=method)

    assert response.status_code == 200
    assert [request.method for request in relay.requests] == [method]
    # (a HEAD response has no body, so look the capture up through the list)
    newest = api_client.get(f"{HOOKS_URL}/{hook['id']}/captures").json()[0]
    assert newest["method"] == method
    assert newest["delivery_status"] == "success"


@pytest.mark.parametrize(
    "body",
    [
        b'{"event":  "paid",\n  "amount": 1999}',  # odd spacing must survive
        b"a=1&b=two+words&c=%E2%9C%93",  # form data is not decoded
        bytes(range(256)) * 4,  # arbitrary binary, includes NUL and invalid UTF-8
        "café ☃".encode(),  # UTF-8 text
        b"\r\n\r\nraw\r\n",
    ],
)
def test_the_raw_body_is_forwarded_byte_for_byte(
    api_client: TestClient, relay: Relay, body: bytes
) -> None:
    hook = make_hook(api_client)

    send(api_client, hook, content=body, headers={"Content-Type": "application/octet-stream"})

    assert relay.requests[0].content == body
    assert relay.requests[0].headers["content-length"] == str(len(body))


def test_an_empty_body_is_forwarded_empty(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)

    send(api_client, hook, method="POST")

    assert relay.requests[0].content == b""


def test_query_parameters_are_forwarded_and_merged_with_the_relay_url_query(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client, relay_url="https://relay.example.com/in?source=hooklens")

    send(api_client, hook, params=[("tag", "a"), ("tag", "b"), ("empty", ""), ("q", "x y&z")])

    url = relay.requests[0].url
    assert url.host == "relay.example.com" and url.path == "/in"
    # Values of one name keep their order. The order BETWEEN different names is
    # not guaranteed: captures.query_params is JSONB, which does not keep key order.
    assert url.params.get_list("source") == ["hooklens"]
    assert url.params.get_list("tag") == ["a", "b"]
    assert url.params.get_list("empty") == [""]
    assert url.params.get_list("q") == ["x y&z"]
    assert len(url.params.multi_items()) == 5


def test_the_path_after_the_token_is_not_part_of_the_relay_target(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client)

    send(api_client, hook, json={})

    assert relay.requests[0].url.path == "/inbound"


def test_ordinary_headers_are_forwarded_and_transport_headers_are_recalculated(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client)
    body = b'{"a": 1}'

    send(
        api_client,
        hook,
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Event-Id": "evt_1",
            "User-Agent": "Stripe/1.0",
            "Stripe-Signature": "t=1,v1=abc",  # not secret-looking: forwarded as is
            # Must NOT be forwarded:
            "Connection": "keep-alive, x-per-hop",
            "X-Per-Hop": "named by Connection",
            "Keep-Alive": "timeout=5",
            "TE": "trailers",
            "Upgrade": "websocket",
            "Proxy-Authorization": "Basic abc",
            "Accept-Encoding": "gzip, br",
            "Host": "evil.example.org",
        },
    )

    sent = relay.requests[0].headers
    assert sent["content-type"] == "application/json"
    assert sent["x-event-id"] == "evt_1"
    assert sent["user-agent"] == "Stripe/1.0"
    assert sent["stripe-signature"] == "t=1,v1=abc"
    for dropped in ("keep-alive", "te", "upgrade", "proxy-authorization", "x-per-hop"):
        assert dropped not in sent
    assert sent["host"] == "relay.example.com"  # recalculated for the destination
    assert sent["content-length"] == str(len(body))  # recalculated, not copied
    assert sent["accept-encoding"] == "identity"
    assert sent.get("connection") != "keep-alive, x-per-hop"


def test_build_forward_headers_drops_hop_by_hop_and_stale_headers() -> None:
    stored = {
        "host": "hooks.example.com",
        "content-length": "999",
        "transfer-encoding": "chunked",
        "connection": "close",
        "content-type": "text/plain",
        "x-keep": "1",
        "authorization": "[REDACTED]",
    }

    forwarded = dict(delivery_service.build_forward_headers(stored, secrets={}))

    assert forwarded == {
        "content-type": "text/plain",
        "x-keep": "1",
        "accept-encoding": "identity",
    }


def test_a_genuine_value_that_looks_like_the_redaction_marker_is_kept() -> None:
    forwarded = dict(
        delivery_service.build_forward_headers({"x-note": "[REDACTED]"}, secrets={})
    )
    assert forwarded["x-note"] == "[REDACTED]"


# --------------------------------------------------------------------------
# Secrets: forwarded to the destination, never exposed
# --------------------------------------------------------------------------


def test_sensitive_headers_are_forwarded_when_a_key_is_configured(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client)

    send(
        api_client,
        hook,
        json={},
        headers={"Authorization": SECRET_VALUE, "X-Api-Key": "key-123", "Cookie": "sid=abc"},
    )

    sent = relay.requests[0].headers
    assert sent["authorization"] == SECRET_VALUE
    assert sent["x-api-key"] == "key-123"
    assert sent["cookie"] == "sid=abc"


def test_secrets_are_stored_encrypted_and_never_returned_by_the_api(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    hook = make_hook(api_client)

    response = send(api_client, hook, json={}, headers={"Authorization": SECRET_VALUE})
    capture_id = response.json()["capture_id"]

    stored = stored_capture(database_engine, capture_id)
    assert stored.relay_secrets and SECRET_VALUE not in stored.relay_secrets
    assert stored.headers["authorization"] == "[REDACTED]"
    everything = "".join(
        [
            api_client.get(f"{HOOKS_URL}/{hook['id']}/captures/{capture_id}").text,
            api_client.get(f"{HOOKS_URL}/{hook['id']}/captures").text,
            api_client.get("/api/captures").text,
            api_client.get(f"{HOOKS_URL}/{hook['id']}/captures/{capture_id}/deliveries").text,
            api_client.get(f"{HOOKS_URL}/{hook['id']}").text,
            response.text,
        ]
    )
    assert SECRET_VALUE not in everything
    assert "relay_secrets" not in everything
    assert "s3cr3t" not in everything


def test_without_a_key_nothing_secret_is_stored_or_forwarded(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    relay.configure(relay_secret_key=None)
    hook = make_hook(api_client)

    response = send(api_client, hook, json={}, headers={"Authorization": SECRET_VALUE, "X-Ok": "1"})

    assert stored_capture(database_engine, response.json()["capture_id"]).relay_secrets is None
    sent = relay.requests[0].headers
    assert "authorization" not in sent  # never forwarded as "[REDACTED]" either
    assert sent["x-ok"] == "1"
    assert only_attempt(api_client, hook, response)["status"] == "success"


def test_a_wrong_key_does_not_break_delivery_it_just_drops_the_secrets(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client)
    response = send(api_client, hook, json={}, headers={"Authorization": SECRET_VALUE})
    capture_id = response.json()["capture_id"]
    relay.requests.clear()
    relay.configure(relay_secret_key=Fernet.generate_key().decode())  # key "rotated"

    replay = api_client.post(f"{HOOKS_URL}/{hook['id']}/captures/{capture_id}/replay", json={})
    assert replay.status_code == 202, replay.text
    relay.drain()

    assert "authorization" not in relay.requests[0].headers
    assert [a["status"] for a in deliveries(api_client, hook, capture_id)] == ["success", "success"]


def test_logs_contain_no_secrets_urls_or_bodies(
    api_client: TestClient, relay: Relay, caplog: pytest.LogCaptureFixture
) -> None:
    hook = make_hook(api_client, relay_url="https://relay.example.com/in?apikey=URL-SECRET")
    relay.handler = lambda request: (_ for _ in ()).throw(httpx.ConnectError("boom"))

    with caplog.at_level(logging.DEBUG):
        send(api_client, hook, content=b"BODY-SECRET", headers={"Authorization": SECRET_VALUE})

    app_logs = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("app"))
    for secret in ("s3cr3t", "URL-SECRET", "BODY-SECRET", hook["token"]):
        assert secret not in app_logs


# --------------------------------------------------------------------------
# Life cycle, history and safety
# --------------------------------------------------------------------------


def test_the_job_is_pending_before_the_worker_runs_and_runs_only_once(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client)

    response = send(api_client, hook, json={"a": 1}, drain=False)
    capture_id = response.json()["capture_id"]

    queued = jobs(api_client, hook, capture_id)
    assert [j["status"] for j in queued] == ["pending"]
    assert queued[0]["attempts"] == []
    assert relay.requests == []

    relay.drain()
    relay.drain()  # a second pass must not send again

    assert len(relay.requests) == 1
    assert deliveries(api_client, hook, capture_id)[0]["status"] == "success"


def test_the_response_does_not_wait_for_the_destination(
    api_client: TestClient, relay: Relay
) -> None:
    """The sender gets its answer while delivery is still only queued."""
    hook = make_hook(api_client)

    response = send(api_client, hook, json={}, drain=False)

    assert response.status_code == 200
    assert relay.requests == []


def test_a_failed_attempt_leaves_the_status_failed_not_processing(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client)
    relay.handler = lambda request: httpx.Response(500)

    response = send(api_client, hook, json={})

    statuses = [a["status"] for a in deliveries(api_client, hook, response.json()["capture_id"])]
    assert statuses == ["failed"]


def test_delivery_history_lists_every_attempt_oldest_first(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client)
    relay.handler = lambda request: httpx.Response(500)
    response = send(api_client, hook, json={})
    capture_id = response.json()["capture_id"]
    relay.handler = lambda request: httpx.Response(200)

    api_client.post(f"{HOOKS_URL}/{hook['id']}/captures/{capture_id}/replay", json={})
    relay.drain()

    history = deliveries(api_client, hook, capture_id)
    assert [(a["attempt_number"], a["status"]) for a in history] == [(1, "failed"), (2, "success")]
    summary = api_client.get(f"{HOOKS_URL}/{hook['id']}/captures").json()[0]
    assert summary["delivery_status"] == "success"  # the newest job decides


def test_attempts_keep_the_destination_they_used_when_the_hook_changes(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client)
    response = send(api_client, hook, json={})
    api_client.patch(f"{HOOKS_URL}/{hook['id']}", json={"relay_url": "https://new.example.com/x"})

    attempt = only_attempt(api_client, hook, response)

    assert attempt["destination_url"] == RELAY_URL


def test_deliveries_endpoint_does_not_cross_hooks(api_client: TestClient, relay: Relay) -> None:
    first = make_hook(api_client)
    second = make_hook(api_client)
    capture_id = send(api_client, first, json={}).json()["capture_id"]

    wrong_hook = api_client.get(f"{HOOKS_URL}/{second['id']}/captures/{capture_id}/deliveries")
    unknown_capture = api_client.get(f"{HOOKS_URL}/{first['id']}/captures/99999/deliveries")
    unknown_hook = api_client.get(f"{HOOKS_URL}/99999/captures/{capture_id}/deliveries")
    bad_id = api_client.get(f"{HOOKS_URL}/{first['id']}/captures/abc/deliveries")

    assert wrong_hook.status_code == 404
    assert unknown_capture.status_code == 404
    assert unknown_hook.status_code == 404
    assert bad_id.status_code == 422


def test_deleting_the_hook_removes_jobs_and_attempts(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    hook = make_hook(api_client)
    send(api_client, hook, json={}, drain=False)

    api_client.delete(f"{HOOKS_URL}/{hook['id']}")
    relay.drain()  # nothing left for the worker to find

    assert relay.requests == []
    with Session(database_engine) as session:
        assert session.exec(select(DeliveryJob)).all() == []
        assert session.exec(select(DeliveryAttempt)).all() == []


# --------------------------------------------------------------------------
# Destination safety
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "relay_url",
    ["http://localhost:9000/in", "http://127.0.0.1/in", "http://10.1.2.3/in", "http://[::1]/in",
     "http://169.254.169.254/latest", "http://printer.local/in"],
)
def test_private_relay_urls_are_rejected_when_a_hook_is_saved(
    api_client: TestClient, relay: Relay, relay_url: str
) -> None:
    created = api_client.post(HOOKS_URL, json={"relay_url": relay_url})
    assert created.status_code == 422
    assert created.json()["detail"][0]["loc"] == ["body", "relay_url"]

    hook = make_hook(api_client)
    updated = api_client.patch(f"{HOOKS_URL}/{hook['id']}", json={"relay_url": relay_url})
    assert updated.status_code == 422
    assert api_client.get(f"{HOOKS_URL}/{hook['id']}").json()["relay_url"] == RELAY_URL


def test_clearing_the_relay_url_is_always_allowed(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    response = api_client.patch(f"{HOOKS_URL}/{hook['id']}", json={"relay_url": None})
    assert response.status_code == 200 and response.json()["relay_url"] is None


def test_private_relay_urls_can_be_allowed_for_local_testing(
    api_client: TestClient, relay: Relay
) -> None:
    relay.configure(relay_allow_private_destinations=True)

    hook = make_hook(api_client, relay_url="http://localhost:9000/in")
    response = send(api_client, hook, json={})

    assert relay.requests[0].url.host == "localhost"
    assert only_attempt(api_client, hook, response)["status"] == "success"


def test_a_private_destination_is_blocked_at_delivery_time_too(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    """A host name that looks public but resolves to a private address."""
    hook = make_hook(api_client)
    relay.resolver = lambda host, port, type=0: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.7", port))
    ]

    response = send(api_client, hook, content=b"kept")

    assert relay.requests == []  # never contacted
    attempt = only_attempt(api_client, hook, response)
    assert attempt["status"] == "failed"
    assert "private network" in attempt["error_message"]
    assert stored_capture(database_engine, response.json()["capture_id"]).body == b"kept"


def test_a_relay_url_saved_before_the_rule_existed_is_still_blocked_at_delivery(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    hook = make_hook(api_client)
    with Session(database_engine) as session:  # simulate an old row, bypassing the API check
        stored = session.get(Hook, hook["id"])
        stored.relay_url = "http://localhost:9000/old"
        session.add(stored)
        session.commit()

    response = send(api_client, hook, json={})

    assert relay.requests == []
    assert only_attempt(api_client, hook, response)["status"] == "failed"


def test_unresolvable_destination_is_a_failed_attempt(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)

    def no_such_host(*args: Any, **kwargs: Any):
        raise socket.gaierror("Name or service not known")

    relay.resolver = no_such_host

    response = send(api_client, hook, json={})

    attempt = only_attempt(api_client, hook, response)
    assert attempt["status"] == "failed"
    assert "could not be resolved" in attempt["error_message"]


# --------------------------------------------------------------------------
# Response preview limits
# --------------------------------------------------------------------------


def test_a_large_reply_is_truncated_and_not_downloaded_in_full(
    api_client: TestClient, relay: Relay
) -> None:
    hook = make_hook(api_client)
    chunks_read = 0

    class Endless(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            nonlocal chunks_read
            for _ in range(100_000):  # ~100 MB if it were read to the end
                chunks_read += 1
                yield b"x" * 1024

    relay.handler = lambda request: httpx.Response(200, stream=Endless())

    response = send(api_client, hook, json={})

    attempt = only_attempt(api_client, hook, response)
    assert attempt["status"] == "success"
    assert attempt["response_preview"] == "x" * 2048 + "…"
    assert chunks_read <= 4


def test_binary_and_compressed_replies_are_not_shown(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)

    relay.handler = lambda request: httpx.Response(200, content=b"\x00\x01\x02binary")
    binary = only_attempt(api_client, hook, send(api_client, hook, json={}))
    assert binary["response_preview"] == "[binary reply not shown]"

    # A real network reply is a stream that has not been decoded yet.
    relay.handler = lambda request: httpx.Response(
        200, stream=httpx.ByteStream(b"\x1f\x8b\x08\x00"), headers={"Content-Encoding": "gzip"}
    )
    capture_id = send(api_client, hook, json={}).json()["capture_id"]
    assert "gzip" in deliveries(api_client, hook, capture_id)[0]["response_preview"]


def test_an_empty_reply_has_no_preview(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    relay.handler = lambda request: httpx.Response(204)

    attempt = only_attempt(api_client, hook, send(api_client, hook, json={}))

    assert attempt["status"] == "success"
    assert attempt["response_preview"] is None


def test_attempt_status_enum_has_the_four_states() -> None:
    assert {s.value for s in DeliveryStatus} == {"pending", "processing", "success", "failed"}
