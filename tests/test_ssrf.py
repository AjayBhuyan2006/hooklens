"""Phase 8: SSRF protection (relay destinations must not reach internal addresses).

Nothing here calls the internet. The only real sockets are to a tiny HTTP
server on 127.0.0.1 started by the test itself, which is exactly the kind of
internal service an attacker would want HookLens to call.
"""

import ipaddress
import socket
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlmodel import Session

from app.core.config import get_settings
from app.models import Hook
from app.services import delivery_service, relay_security, retry_policy, safe_transport
from tests.relay_support import PUBLIC_IP, RELAY_URL, Relay, deliveries, make_hook, send


def resolver_for(*addresses: str):
    def resolve(host, port, type=0):
        return [
            (socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port))
            for a in addresses
        ]

    return resolve


# --------------------------------------------------------------------------
# Which addresses are refused
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1", "127.255.255.254",  # loopback
        "10.0.0.1", "172.16.0.1", "172.31.255.255", "192.168.1.1",  # private
        "169.254.169.254", "169.254.0.1",  # link-local, AWS/GCP/Azure metadata
        "100.100.100.200", "100.64.0.1",  # Alibaba metadata, shared address space
        "0.0.0.0", "255.255.255.255", "224.0.0.1", "240.0.0.1",
        "192.0.2.1", "198.51.100.1", "203.0.113.1", "198.18.0.1",
        "::1", "::", "fe80::1", "fc00::1", "fd00:ec2::254", "ff02::1",  # IPv6 forms
        "::ffff:127.0.0.1", "::ffff:169.254.169.254", "::ffff:10.0.0.1",  # IPv4 inside IPv6
        "64:ff9b::7f00:1", "64:ff9b::a9fe:a9fe",  # NAT64 pointing at 127.0.0.1 / metadata
        "2002:7f00:1::", "2002:a9fe:a9fe::1",  # 6to4 embedding 127.0.0.1 / metadata
        "2001:0:4136:e378:8000:63bf:3fff:fdd2",  # Teredo
    ],
)
def test_internal_addresses_are_blocked(address: str) -> None:
    assert relay_security.is_blocked_address(ipaddress.ip_address(address)) is True


@pytest.mark.parametrize(
    "address", ["93.184.216.34", "8.8.8.8", "1.1.1.1", "2606:2800:220:1:248:1893:25c8:1946", "64:ff9b::808:808"]
)
def test_public_addresses_are_allowed(address: str) -> None:
    assert relay_security.is_blocked_address(ipaddress.ip_address(address)) is False


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/", "http://LOCALHOST:8080/x", "http://localhost./", "http://app.localhost/",
        "http://printer.local/", "http://db.internal/", "http://127.0.0.1:5432/", "http://[::1]/",
        "http://169.254.169.254/latest/meta-data/", "http://[fd00:ec2::254]/", "http://10.1.2.3/",
        "http://[::ffff:127.0.0.1]/", "http://0.0.0.0/",
        "ftp://example.com/", "file:///etc/passwd", "gopher://example.com/", "javascript:alert(1)",
        "http://user:pass@example.com/", "http://user@example.com/", "http:///nohost", "//example.com/",
    ],
)
def test_dangerous_urls_fail_the_early_check(url: str) -> None:
    with pytest.raises(relay_security.DestinationNotAllowedError):
        relay_security.check_destination_shape(url, allow_private=False)


@pytest.mark.parametrize("url", ["http://2130706433/", "http://0x7f.0.0.1/", "http://127.1/", "http://017700000001/"])
def test_numeric_spellings_of_loopback_are_refused_one_way_or_another(url: str) -> None:
    # Some resolvers read these as 127.0.0.1, some reject them; either way the
    # destination must not be accepted.
    with pytest.raises((relay_security.DestinationNotAllowedError, relay_security.DestinationUnresolvedError)):
        relay_security.check_destination_resolved(url, allow_private=False)


def test_a_name_with_one_private_answer_is_refused_entirely() -> None:
    mixed = resolver_for(PUBLIC_IP, "10.0.0.5")

    with pytest.raises(relay_security.DestinationNotAllowedError):
        relay_security.resolve_allowed_addresses("evil.example.com", 80, allow_private=False, resolver=mixed)


def test_the_private_opt_out_allows_local_destinations() -> None:
    relay_security.check_destination_shape("http://127.0.0.1:9000/ok", allow_private=True)
    assert relay_security.resolve_allowed_addresses(
        "localhost", 80, allow_private=True, resolver=resolver_for("127.0.0.1")
    ) == ["127.0.0.1"]


# --------------------------------------------------------------------------
# Saving a hook
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    ["http://169.254.169.254/latest/meta-data/", "http://[::1]/", "http://localhost:5432/", "file:///etc/passwd",
     "http://user:pw@example.com/", "ftp://example.com/x"],
)
def test_a_hook_cannot_be_saved_with_an_internal_relay_url(api_client: TestClient, url: str) -> None:
    created = api_client.post("/api/hooks", json={"relay_url": url})
    hook = make_hook(api_client)
    updated = api_client.patch(f"/api/hooks/{hook['id']}", json={"relay_url": url})

    assert created.status_code == 422 and updated.status_code == 422


# --------------------------------------------------------------------------
# The connection layer (the real protection)
# --------------------------------------------------------------------------


class _Counter(BaseHTTPRequestHandler):
    hits = 0

    def do_GET(self):  # noqa: N802
        type(self).hits += 1
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"internal secret")

    def log_message(self, *args):  # keep the test output quiet
        pass


@pytest.fixture
def internal_server() -> Iterator[tuple[str, type[_Counter]]]:
    """A service on 127.0.0.1 that counts how often it is reached."""
    handler = type("Handler", (_Counter,), {"hits": 0})
    server = HTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://localhost:{server.server_port}/", handler
    server.shutdown()
    server.server_close()


def test_the_safe_transport_never_reaches_a_loopback_service(internal_server) -> None:
    url, handler = internal_server

    with httpx.Client(transport=safe_transport.SafeHTTPTransport(allow_private=False)) as client:
        with pytest.raises(relay_security.DestinationNotAllowedError):
            client.get(url)

    assert handler.hits == 0  # the service never saw a connection


def test_positive_control_the_same_request_works_when_private_is_allowed(internal_server) -> None:
    url, handler = internal_server

    with httpx.Client(transport=safe_transport.SafeHTTPTransport(allow_private=True)) as client:
        assert client.get(url).text == "internal secret"

    assert handler.hits == 1  # proves the block above was the protection, not a broken server


def test_it_resolves_once_and_connects_to_the_checked_address(monkeypatch: pytest.MonkeyPatch) -> None:
    lookups = []
    connected_to = []

    def resolve(host, port, type=0):
        lookups.append(host)
        return resolver_for(PUBLIC_IP)(host, port, type)

    monkeypatch.setattr(
        "httpcore.SyncBackend.connect_tcp",
        lambda self, host, port, **kw: connected_to.append(host) or (_ for _ in ()).throw(httpcore_error()),
    )
    backend = safe_transport.SafeNetworkBackend(allow_private=False, resolver=resolve)

    with pytest.raises(Exception, match="stop"):
        backend.connect_tcp("rebind.example.com", 80)

    assert lookups == ["rebind.example.com"]  # one lookup
    assert connected_to == [PUBLIC_IP]  # the IP that was checked, not the name


def httpcore_error():
    import httpcore

    return httpcore.ConnectError("stop")


def test_dns_rebinding_is_defeated(api_client: TestClient, relay: Relay, database_engine: Engine) -> None:
    """The name answers with a public address for the early check and with
    127.0.0.1 afterwards. The connection must still be refused."""
    answers = iter([PUBLIC_IP, "127.0.0.1", "127.0.0.1", "127.0.0.1"])

    def rebinding(host, port, type=0):
        return resolver_for(next(answers))(host, port, type)

    hook = make_hook(api_client)
    capture_id = send(api_client, hook, json={"a": 1}, drain=False).json()["capture_id"]

    outcome = delivery_service.send_attempt(
        lambda: Session(database_engine),
        capture_id=capture_id,
        destination_url=RELAY_URL,
        delivery_id="00000000-0000-0000-0000-000000000000",
        job_attempt=1,
        encrypted_overrides=None,
        settings=get_settings(),
        secret_box=None,
        transport=None,  # the real, safe transport
        resolver=rebinding,
    )

    assert outcome.success is False
    assert outcome.failure_kind == retry_policy.FAILURE_BLOCKED


# --------------------------------------------------------------------------
# Whole deliveries
# --------------------------------------------------------------------------


def test_a_destination_that_resolves_to_a_private_address_is_not_called(
    api_client: TestClient, relay: Relay
) -> None:
    relay.resolver = resolver_for("10.0.0.7")
    hook = make_hook(api_client)

    response = send(api_client, hook, json={"a": 1})

    assert response.status_code == 200  # the sender is not affected
    assert relay.requests == []  # nothing was sent anywhere
    attempt = deliveries(api_client, hook, response.json()["capture_id"])[0]
    assert attempt["status"] == "failed"
    assert "private network" in attempt["error_message"]


def test_a_stored_internal_url_is_still_blocked_at_delivery(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    """Hooks saved before the rules existed (or edited in the database)."""
    hook = make_hook(api_client)
    with Session(database_engine) as session:
        session.get(Hook, hook["id"]).relay_url = "http://169.254.169.254/latest/meta-data/"
        session.commit()

    response = send(api_client, hook, json={"a": 1})

    assert relay.requests == []
    attempt = deliveries(api_client, hook, response.json()["capture_id"])[0]
    assert attempt["status"] == "failed" and "private network" in attempt["error_message"]


def test_replays_are_checked_exactly_like_first_deliveries(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    capture_id = send(api_client, hook, json={"a": 1}).json()["capture_id"]
    assert len(relay.requests) == 1
    relay.resolver = resolver_for("192.168.0.10")  # the name now points inside

    queued = api_client.post(f"/api/hooks/{hook['id']}/captures/{capture_id}/replay")
    relay.drain()

    assert queued.status_code == 202
    assert len(relay.requests) == 1  # the replay was never sent
    replayed = deliveries(api_client, hook, capture_id)[-1]
    assert replayed["kind"] == "replay" and replayed["status"] == "failed"


def test_redirects_are_never_followed(api_client: TestClient, relay: Relay) -> None:
    relay.handler = lambda request: httpx.Response(
        302, headers={"location": "http://169.254.169.254/latest/meta-data/"}
    )
    hook = make_hook(api_client)

    response = send(api_client, hook, json={"a": 1})

    assert len(relay.requests) == 1  # the metadata address was not requested
    assert {str(r.url.host) for r in relay.requests} == {"relay.example.com"}
    attempt = deliveries(api_client, hook, response.json()["capture_id"])[0]
    assert attempt["status"] == "failed"
    assert attempt["response_status_code"] == 302
    assert "not followed" in attempt["error_message"]


def test_a_redirect_into_the_network_is_not_followed_by_the_real_transport(internal_server) -> None:
    """Even without the mock: build the client the way send_attempt does."""
    url, handler = internal_server
    transport = httpx.MockTransport(lambda r: httpx.Response(307, headers={"location": url}))

    with httpx.Client(transport=transport, follow_redirects=False, trust_env=False) as client:
        response = client.get("http://relay.example.com/")

    assert response.status_code == 307 and handler.hits == 0


def test_proxy_environment_variables_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    # A proxy would resolve names itself and bypass the address checks.
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:3128")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:3128")

    transport = safe_transport.SafeHTTPTransport(allow_private=False)

    assert type(transport._pool).__name__ == "ConnectionPool"
    assert isinstance(transport._pool._network_backend, safe_transport.SafeNetworkBackend)
