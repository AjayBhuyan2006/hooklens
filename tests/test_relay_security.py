import socket

import pytest

from app.services import relay_security as rs

PUBLIC_IP = "93.184.216.34"


def fake_resolver(*addresses: str):
    def resolve(host, port, type=0):  # same shape as socket.getaddrinfo
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port)) for address in addresses]

    return resolve


@pytest.mark.parametrize(
    "url",
    ["https://example.com/hook", "http://example.com:8080/in?x=1", f"http://{PUBLIC_IP}/in", "HTTPS://EXAMPLE.COM"],
)
def test_public_destinations_are_allowed(url: str) -> None:
    rs.check_destination_shape(url, allow_private=False)


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/in",
        "http://LOCALHOST:9000/in",
        "http://localhost./in",
        "http://app.localhost/in",
        "http://printer.local/in",
        "http://db.internal/in",
        "http://127.0.0.1/in",
        "http://127.1.2.3/in",
        "http://10.0.0.5/in",
        "http://172.16.0.1/in",
        "http://192.168.1.1/in",
        "http://169.254.169.254/latest/meta-data",
        "http://100.64.0.1/in",
        "http://0.0.0.0/in",
        "http://[::1]/in",
        "http://[fe80::1]/in",
        "http://[fc00::1]/in",
        "http://[::ffff:127.0.0.1]/in",
        "http://[::ffff:10.0.0.1]/in",
    ],
)
def test_local_and_private_destinations_are_blocked(url: str) -> None:
    with pytest.raises(rs.DestinationNotAllowedError):
        rs.check_destination_shape(url, allow_private=False)


@pytest.mark.parametrize(
    "url",
    ["ftp://example.com/x", "file:///etc/passwd", "javascript:alert(1)", "http://", "example.com", "http://example.com:99999/x"],
)
def test_other_schemes_and_malformed_urls_are_blocked(url: str) -> None:
    with pytest.raises(rs.DestinationNotAllowedError):
        rs.check_destination_shape(url, allow_private=True)  # even when private is allowed


def test_private_destinations_can_be_allowed_for_local_testing() -> None:
    rs.check_destination_shape("http://localhost:9000/in", allow_private=True)
    rs.check_destination_shape("http://10.0.0.5/in", allow_private=True)


def test_resolved_check_blocks_a_name_that_points_to_a_private_address() -> None:
    with pytest.raises(rs.DestinationNotAllowedError):
        rs.check_destination_resolved(
            "https://innocent.example.com/in", allow_private=False, resolver=fake_resolver("10.0.0.7")
        )


def test_resolved_check_judges_every_address() -> None:
    with pytest.raises(rs.DestinationNotAllowedError):
        rs.check_destination_resolved(
            "https://mixed.example.com/in",
            allow_private=False,
            resolver=fake_resolver(PUBLIC_IP, "127.0.0.1"),
        )


def test_resolved_check_passes_for_public_addresses() -> None:
    rs.check_destination_resolved(
        "https://example.com/in", allow_private=False, resolver=fake_resolver(PUBLIC_IP)
    )


def test_unresolvable_names_are_reported_separately() -> None:
    def failing(*args, **kwargs):
        raise socket.gaierror("no such host")

    with pytest.raises(rs.DestinationUnresolvedError):
        rs.check_destination_resolved("https://nope.example.com/in", allow_private=False, resolver=failing)


def test_resolution_is_skipped_when_private_destinations_are_allowed() -> None:
    def must_not_be_called(*args, **kwargs):
        raise AssertionError("no DNS lookup expected")

    rs.check_destination_resolved("http://localhost:9000/in", allow_private=True, resolver=must_not_be_called)
