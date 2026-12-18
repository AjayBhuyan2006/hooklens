"""An HTTP transport that cannot be talked into connecting to internal addresses.

How a normal client works: it takes the host name from the URL, asks DNS for an
address, and connects. A "validate the URL, then let the client connect" design
therefore has two DNS lookups, and an attacker who controls the DNS server for
their domain can answer the first (the check) with a public address and the
second (the connection) with 127.0.0.1 or 169.254.169.254. That is DNS rebinding,
a time-of-check/time-of-use bug.

This transport removes the gap. Its network backend is the only code that opens
sockets, and it does, in one step:

    1. resolve the host name (one lookup),
    2. refuse unless EVERY returned address is allowed (relay_security),
    3. connect to one of those very addresses, as an IP literal.

The connection never uses the name again, so there is nothing left to rebind.
For https, the TLS handshake still sends the original host name (SNI) and the
certificate is verified against it, so connecting to an IP does not weaken TLS.
The Host header is also unchanged.

Used for initial deliveries and replays alike, because both run in the worker
through delivery_service.send_attempt. Redirects are never followed (the
client is created with follow_redirects=False), so a destination cannot send us
on to an address that was not checked.
"""

import socket
from collections.abc import Iterable

import httpcore
import httpx

from app.services import relay_security


class SafeNetworkBackend(httpcore.SyncBackend):
    def __init__(
        self,
        *,
        allow_private: bool = False,
        resolver: relay_security.Resolver = socket.getaddrinfo,
    ) -> None:
        super().__init__()
        self._allow_private = allow_private
        self._resolver = resolver

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable | None = None,
    ) -> httpcore.NetworkStream:
        # Raises DestinationNotAllowedError / DestinationUnresolvedError (both
        # plain exceptions, never swallowed by the HTTP library).
        addresses = relay_security.resolve_allowed_addresses(
            host, port, allow_private=self._allow_private, resolver=self._resolver
        )
        last_error: Exception | None = None
        for address in addresses:
            try:
                # `address` is an IP literal, so no further DNS lookup happens.
                return super().connect_tcp(
                    address,
                    port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                last_error = exc
        assert last_error is not None  # resolve_allowed_addresses never returns []
        raise last_error


class SafeHTTPTransport(httpx.HTTPTransport):
    """httpx's normal transport with the checking network backend plugged in."""

    def __init__(
        self,
        *,
        allow_private: bool = False,
        resolver: relay_security.Resolver = socket.getaddrinfo,
    ) -> None:
        super().__init__(trust_env=False)
        # httpx builds its connection pool inside __init__ with the default
        # network backend; replace it with one that uses ours. (httpx is pinned
        # in requirements.txt, and a test fails loudly if this ever breaks.)
        self._pool.close()
        self._pool = httpcore.ConnectionPool(
            ssl_context=httpx.create_ssl_context(trust_env=False),
            max_connections=10,
            max_keepalive_connections=0,
            keepalive_expiry=0,
            http1=True,
            http2=False,
            network_backend=SafeNetworkBackend(allow_private=allow_private, resolver=resolver),
        )
