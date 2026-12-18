"""Rules for where a relay is allowed to send requests (SSRF protection).

SSRF (Server-Side Request Forgery) means tricking the server into calling
something it should not: http://localhost:5432, a private network, or a cloud
metadata address such as http://169.254.169.254/ that hands out credentials.
Users choose relay URLs, so HookLens must assume some of them are hostile.

The defence has two layers:

1. EARLY, friendly checks (this module): the scheme must be http or https, no
   user name or password in the URL, no localhost-style names, no literal
   private/loopback/link-local/reserved IP address. Used when a hook is saved,
   so a mistake is reported at once, and again just before a delivery.
   These checks are NOT the protection. A host name can look harmless and
   still resolve to 127.0.0.1, and a DNS server can answer differently from one
   lookup to the next (DNS rebinding). A check that resolves the name and
   then lets the HTTP client resolve it AGAIN is a time-of-check/time-of-use race.

2. THE REAL PROTECTION (services/safe_transport.py): the HTTP client is given a
   connection layer that resolves the host name ONCE, checks every address
   with is_blocked_address() below, and connects to the very address it
   checked, never to the name. There is no second lookup to rebind. TLS still
   verifies the certificate against the original host name. Redirects are not
   followed, so a destination cannot bounce a request to an unchecked address.

Setting RELAY_ALLOW_PRIVATE_DESTINATIONS=true switches all of this off. It
exists only so you can relay to a receiver on your own machine while developing.
"""

import ipaddress
import socket
from collections.abc import Callable
from urllib.parse import urlsplit

Resolver = Callable[..., list]  # same shape as socket.getaddrinfo

BLOCKED_NAME_SUFFIXES = (".localhost", ".local", ".internal", ".localdomain")
BLOCKED_NAMES = frozenset({"localhost", "localhost.localdomain"})


class DestinationNotAllowedError(Exception):
    """The destination is not allowed. The message is safe to show to users."""


class DestinationUnresolvedError(Exception):
    """The destination's host name could not be resolved."""


# IPv6 forms that carry an IPv4 address inside them. Reaching 127.0.0.1 through
# "64:ff9b::7f00:1" (NAT64) or "2002:7f00:1::" (6to4) must not be possible.
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL = ipaddress.ip_network("64:ff9b:1::/48")
_SIX_TO_FOUR = ipaddress.ip_network("2002::/16")
_TEREDO = ipaddress.ip_network("2001::/32")


def is_blocked_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True if HookLens must not connect to this address.

    Allowed means "a normal, globally routable, unicast address". Everything
    else is refused: loopback (127/8, ::1), private (10/8, 172.16/12, 192.168/16,
    fc00::/7), link-local (169.254/16, which includes the cloud metadata address
    169.254.169.254, and fe80::/10), shared address space (100.64/10), the
    unspecified address (0.0.0.0, ::), multicast, documentation and other
    reserved ranges.
    """
    if isinstance(address, ipaddress.IPv6Address):
        # "::ffff:127.0.0.1" is an IPv4 address in IPv6 clothing; judge the inner one.
        if address.ipv4_mapped:
            return is_blocked_address(address.ipv4_mapped)
        if address in _NAT64:
            return is_blocked_address(ipaddress.IPv4Address(int(address) & 0xFFFFFFFF))
        if address in _SIX_TO_FOUR:
            return is_blocked_address(ipaddress.IPv4Address((int(address) >> 80) & 0xFFFFFFFF))
        if address in _NAT64_LOCAL or address in _TEREDO:
            return True
    return not address.is_global or address.is_multicast


_is_blocked_address = is_blocked_address  # older name, kept for the existing tests


def _parse(url: str):
    try:
        parts = urlsplit(url)
        hostname = parts.hostname
        parts.port  # noqa: B018  (raises ValueError for an invalid port)
    except ValueError as exc:
        raise DestinationNotAllowedError("The address is not a valid URL.") from exc
    if parts.scheme.lower() not in ("http", "https"):
        raise DestinationNotAllowedError("The address must start with http:// or https://.")
    if not hostname:
        raise DestinationNotAllowedError("The address needs a host name.")
    if parts.username is not None or parts.password is not None:
        raise DestinationNotAllowedError("The address must not contain a user name or password.")
    return parts, hostname.rstrip(".").lower()


def check_destination_shape(url: str, *, allow_private: bool) -> None:
    """Check that needs no network: scheme, host name and literal IP addresses.

    Used when a hook is saved, so a mistake is reported straight away.
    """
    _, hostname = _parse(url)
    if allow_private:
        return
    if hostname in BLOCKED_NAMES or hostname.endswith(BLOCKED_NAME_SUFFIXES):
        raise DestinationNotAllowedError(
            "Addresses on localhost or a private network are not allowed."
        )
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        return  # a normal host name; it is resolved and checked at delivery time
    if _is_blocked_address(address):
        raise DestinationNotAllowedError(
            "Addresses on localhost or a private network are not allowed."
        )


def resolve_allowed_addresses(
    hostname: str,
    port: int,
    *,
    allow_private: bool,
    resolver: Resolver = socket.getaddrinfo,
) -> list[str]:
    """Resolve a host name and return the addresses it may connect to.

    EVERY address the name resolves to must be allowed. If even one is blocked
    the whole name is refused: a name that answers with both a public and a
    private address is exactly what an attacker would configure, hoping the
    client picks the private one.
    """
    try:
        results = resolver(hostname, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as exc:
        raise DestinationUnresolvedError("The destination host name could not be resolved.") from exc
    addresses: list[str] = []
    for result in results:
        text = result[4][0].split("%")[0]
        try:
            address = ipaddress.ip_address(text)
        except ValueError as exc:
            raise DestinationNotAllowedError("The destination resolved to an invalid address.") from exc
        if not allow_private and is_blocked_address(address):
            raise DestinationNotAllowedError(
                "The destination resolves to localhost or a private network address."
            )
        if text not in addresses:
            addresses.append(text)
    if not addresses:
        raise DestinationUnresolvedError("The destination host name could not be resolved.")
    return addresses


def check_destination_resolved(
    url: str, *, allow_private: bool, resolver: Resolver = socket.getaddrinfo
) -> None:
    """The pre-delivery check: resolve the host name and judge EVERY address.

    Only an early, friendly failure. The connection layer repeats the check on
    the address it really connects to (see the module docstring).
    """
    parts, hostname = _parse(url)
    check_destination_shape(url, allow_private=allow_private)
    if allow_private:
        return
    port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
    resolve_allowed_addresses(hostname, port, allow_private=allow_private, resolver=resolver)
