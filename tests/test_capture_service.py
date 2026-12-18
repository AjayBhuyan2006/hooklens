"""Unit tests for header redaction and query normalisation (no database)."""

import pytest

from app.services.capture_service import (
    REDACTED_VALUE,
    is_sensitive_header,
    normalize_query_params,
    redact_headers,
)


@pytest.mark.parametrize(
    "name",
    [
        "Authorization",
        "AUTHORIZATION",
        "authorization",
        "Proxy-Authorization",
        "Cookie",
        "COOKIE",
        "Set-Cookie",
        "X-Api-Key",
        "X-Auth-Token",
        "X-CSRF-Token",
        "X-My-App-Secret",  # caught by the keyword rule
        "X-Db-Password",
        "X-Custom-Token-Value",
    ],
)
def test_sensitive_header_names_are_detected(name: str) -> None:
    assert is_sensitive_header(name)


@pytest.mark.parametrize(
    "name",
    [
        "Content-Type",
        "User-Agent",
        "X-GitHub-Event",
        "Stripe-Signature",
        "X-Hub-Signature-256",
        "X-Request-Id",
    ],
)
def test_ordinary_headers_are_not_redacted(name: str) -> None:
    assert not is_sensitive_header(name)


def test_redact_headers_replaces_only_sensitive_values() -> None:
    result = redact_headers(
        [
            ("Authorization", "Bearer super-secret"),
            ("Content-Type", "application/json"),
            ("COOKIE", "sid=abc"),
        ]
    )

    assert result == {
        "authorization": REDACTED_VALUE,
        "content-type": "application/json",
        "cookie": REDACTED_VALUE,
    }


def test_repeated_headers_are_joined() -> None:
    result = redact_headers([("X-Multi", "a"), ("x-multi", "b"), ("X-Other", "c")])

    assert result == {"x-multi": "a, b", "x-other": "c"}


def test_repeated_sensitive_headers_are_redacted_once() -> None:
    result = redact_headers([("Cookie", "a=1"), ("Cookie", "b=2")])

    assert result == {"cookie": REDACTED_VALUE}


def test_empty_headers() -> None:
    assert redact_headers([]) == {}


def test_query_params_are_always_lists() -> None:
    assert normalize_query_params([("a", "1"), ("b", "2")]) == {"a": ["1"], "b": ["2"]}


def test_repeated_query_params_keep_every_value_in_order() -> None:
    result = normalize_query_params([("tag", "a"), ("x", "1"), ("tag", "b"), ("tag", "a")])

    assert result == {"tag": ["a", "b", "a"], "x": ["1"]}


def test_blank_query_values_are_kept() -> None:
    assert normalize_query_params([("flag", "")]) == {"flag": [""]}


def test_nul_characters_are_made_safe_for_jsonb() -> None:
    assert normalize_query_params([("a\x00b", "c\x00")]) == {"a\\x00b": ["c\\x00"]}
    assert redact_headers([("x-a", "v\x00")]) == {"x-a": "v\\x00"}
