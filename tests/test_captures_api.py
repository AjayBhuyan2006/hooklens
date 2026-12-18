import base64
import re
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event

HOOKS_URL = "/api/hooks"
CAPTURES_URL = "/api/captures"
TOTAL = "x-total-count"


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def make_hook(client: TestClient, **body: Any) -> dict[str, Any]:
    response = client.post(HOOKS_URL, json=body)
    assert response.status_code == 201, response.text
    return response.json()


def send(client: TestClient, hook: dict[str, Any], method: str = "POST", **kwargs: Any) -> int:
    response = client.request(method, f"/hook/{hook['token']}", **kwargs)
    assert response.status_code == 200, response.text
    return response.json()["capture_id"]


def captures_url(hook: dict[str, Any], capture_id: int | None = None) -> str:
    base = f"{HOOKS_URL}/{hook['id']}/captures"
    return base if capture_id is None else f"{base}/{capture_id}"


@pytest.fixture
def hook(api_client: TestClient) -> dict[str, Any]:
    return make_hook(api_client, name="inspector tests")


# --------------------------------------------------------------------------
# GET /api/hooks/{hook_id}/captures
# --------------------------------------------------------------------------


def test_list_is_empty_for_a_hook_without_captures(
    api_client: TestClient, hook: dict[str, Any]
) -> None:
    response = api_client.get(captures_url(hook))

    assert response.status_code == 200
    assert response.json() == []
    assert response.headers[TOTAL] == "0"


def test_list_returns_summaries_newest_first(
    api_client: TestClient, hook: dict[str, Any]
) -> None:
    first = send(api_client, hook, content=b"one", headers={"Content-Type": "text/plain"})
    second = send(api_client, hook, "PUT", content=b'{"a": 1}', headers={"Content-Type": "application/json"})

    response = api_client.get(captures_url(hook))

    assert response.status_code == 200
    rows = response.json()
    assert [row["id"] for row in rows] == [second, first]
    newest = rows[0]
    assert newest["method"] == "PUT"
    assert newest["hook_id"] == hook["id"]
    assert newest["path"] == f"/hook/{hook['token']}"
    assert newest["content_type"] == "application/json"
    assert newest["body_size"] == len(b'{"a": 1}')
    assert newest["ip_address"] == "testclient"
    assert newest["received_at"]


def test_list_summaries_do_not_expose_headers_or_body(
    api_client: TestClient, hook: dict[str, Any]
) -> None:
    send(api_client, hook, content=b"secret-payload", headers={"X-Thing": "yes"})

    row = api_client.get(captures_url(hook)).json()[0]

    assert set(row) == {
        "id", "hook_id", "method", "path", "ip_address",
        "content_type", "event_name", "body_size", "received_at", "delivery_status",
    }  # fmt: skip


def test_list_content_type_is_null_when_not_sent(
    api_client: TestClient, hook: dict[str, Any]
) -> None:
    send(api_client, hook, "GET")

    assert api_client.get(captures_url(hook)).json()[0]["content_type"] is None


def test_list_pagination_and_total_count(
    api_client: TestClient, hook: dict[str, Any]
) -> None:
    ids = [send(api_client, hook, content=f"n{i}".encode()) for i in range(5)][::-1]

    def page(**params: int) -> tuple[list[int], str]:
        response = api_client.get(captures_url(hook), params=params)
        assert response.status_code == 200
        return [row["id"] for row in response.json()], response.headers[TOTAL]

    assert page(limit=2) == (ids[0:2], "5")
    assert page(skip=2, limit=2) == (ids[2:4], "5")
    assert page(skip=4, limit=2) == (ids[4:5], "5")
    assert page(skip=10) == ([], "5")


@pytest.mark.parametrize(
    "params",
    [{"skip": -1}, {"limit": 0}, {"limit": 101}, {"limit": "abc"}],
)
def test_list_rejects_invalid_pagination(
    api_client: TestClient, hook: dict[str, Any], params: dict[str, Any]
) -> None:
    assert api_client.get(captures_url(hook), params=params).status_code == 422


def test_list_only_contains_this_hooks_captures(api_client: TestClient) -> None:
    mine = make_hook(api_client, name="mine")
    other = make_hook(api_client, name="other")
    my_capture = send(api_client, mine, content=b"mine")
    send(api_client, other, content=b"other")

    response = api_client.get(captures_url(mine))

    assert [row["id"] for row in response.json()] == [my_capture]
    assert response.headers[TOTAL] == "1"


def test_list_for_unknown_hook_is_404(api_client: TestClient) -> None:
    response = api_client.get(f"{HOOKS_URL}/999999/captures")

    assert response.status_code == 404
    assert response.json() == {"detail": "Hook not found"}


@pytest.mark.parametrize("hook_id", ["0", "-1", "abc", "2147483648"])
def test_list_rejects_invalid_hook_ids(api_client: TestClient, hook_id: str) -> None:
    assert api_client.get(f"{HOOKS_URL}/{hook_id}/captures").status_code == 422


# --------------------------------------------------------------------------
# GET /api/hooks/{hook_id}/captures/{capture_id}
# --------------------------------------------------------------------------


def test_detail_returns_the_full_capture(
    api_client: TestClient, hook: dict[str, Any]
) -> None:
    capture_id = send(
        api_client,
        hook,
        content=b'{"event": "ping"}',
        headers={"Content-Type": "application/json", "Authorization": "Bearer s3cr3t-bearer-value", "X-Source": "test"},
        params=[("tag", "a"), ("tag", "b")],
    )

    response = api_client.get(captures_url(hook, capture_id))

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == capture_id
    assert body["hook_id"] == hook["id"]
    assert body["method"] == "POST"
    assert body["content_type"] == "application/json"
    assert body["body"] == '{"event": "ping"}'
    assert body["body_encoding"] == "utf-8"
    assert body["body_size"] == len(b'{"event": "ping"}')
    assert body["query_params"] == {"tag": ["a", "b"]}
    assert body["headers"]["x-source"] == "test"
    assert body["headers"]["authorization"] == "[REDACTED]"
    assert "s3cr3t-bearer-value" not in response.text


def test_detail_empty_body(api_client: TestClient, hook: dict[str, Any]) -> None:
    capture_id = send(api_client, hook, "GET")

    body = api_client.get(captures_url(hook, capture_id)).json()

    assert body["body"] == ""
    assert body["body_encoding"] == "utf-8"
    assert body["body_size"] == 0


def test_detail_unicode_text_is_sent_as_text(
    api_client: TestClient, hook: dict[str, Any]
) -> None:
    capture_id = send(api_client, hook, content="héllo ✓".encode())

    body = api_client.get(captures_url(hook, capture_id)).json()

    assert body["body"] == "héllo ✓"
    assert body["body_encoding"] == "utf-8"


@pytest.mark.parametrize(
    "raw",
    [
        bytes(range(256)),
        b"\xff\xfe\x00\x80",  # not valid UTF-8
        b"valid text\x00with a NUL",  # valid UTF-8 but binary
    ],
    ids=["all-bytes", "invalid-utf8", "nul-in-text"],
)
def test_detail_binary_body_is_base64_and_lossless(
    api_client: TestClient, hook: dict[str, Any], raw: bytes
) -> None:
    capture_id = send(api_client, hook, content=raw)

    body = api_client.get(captures_url(hook, capture_id)).json()

    assert body["body_encoding"] == "base64"
    assert base64.b64decode(body["body"]) == raw
    assert body["body_size"] == len(raw)


def test_capture_of_another_hook_is_404(api_client: TestClient) -> None:
    mine = make_hook(api_client, name="mine")
    other = make_hook(api_client, name="other")
    others_capture = send(api_client, other, content=b"private")

    response = api_client.get(captures_url(mine, others_capture))

    assert response.status_code == 404
    assert response.json() == {"detail": "Capture not found"}
    assert "private" not in response.text
    # ...while the owner can still read it.
    assert api_client.get(captures_url(other, others_capture)).status_code == 200


def test_unknown_capture_is_404(api_client: TestClient, hook: dict[str, Any]) -> None:
    response = api_client.get(captures_url(hook, 999999))

    assert response.status_code == 404
    assert response.json() == {"detail": "Capture not found"}


def test_detail_for_unknown_hook_is_404(api_client: TestClient) -> None:
    response = api_client.get(f"{HOOKS_URL}/999999/captures/1")

    assert response.status_code == 404
    assert response.json() == {"detail": "Hook not found"}


@pytest.mark.parametrize("capture_id", ["0", "-3", "abc", "2147483648"])
def test_detail_rejects_invalid_capture_ids(
    api_client: TestClient, hook: dict[str, Any], capture_id: str
) -> None:
    assert api_client.get(f"{captures_url(hook)}/{capture_id}").status_code == 422


def test_captures_disappear_with_their_hook(
    api_client: TestClient, hook: dict[str, Any]
) -> None:
    capture_id = send(api_client, hook, content=b"x")
    api_client.delete(f"{HOOKS_URL}/{hook['id']}")

    assert api_client.get(captures_url(hook)).status_code == 404
    assert api_client.get(captures_url(hook, capture_id)).status_code == 404
    assert api_client.get(CAPTURES_URL).json() == []


# --------------------------------------------------------------------------
# GET /api/captures (recent requests across all hooks)
# --------------------------------------------------------------------------


def test_recent_captures_span_hooks_and_name_them(api_client: TestClient) -> None:
    named = make_hook(api_client, name="Stripe")
    unnamed = make_hook(api_client)
    first = send(api_client, named, content=b"1")
    second = send(api_client, unnamed, content=b"2")

    response = api_client.get(CAPTURES_URL)

    assert response.status_code == 200
    rows = response.json()
    assert [(row["id"], row["hook_name"]) for row in rows] == [(second, None), (first, "Stripe")]
    assert rows[1]["hook_id"] == named["id"]
    assert response.headers[TOTAL] == "2"
    assert "headers" not in rows[0] and "body" not in rows[0]


def test_recent_captures_pagination(api_client: TestClient, hook: dict[str, Any]) -> None:
    ids = [send(api_client, hook, content=b"x") for _ in range(4)][::-1]

    response = api_client.get(CAPTURES_URL, params={"skip": 1, "limit": 2})

    assert [row["id"] for row in response.json()] == ids[1:3]
    assert response.headers[TOTAL] == "4"


def test_recent_captures_empty(api_client: TestClient) -> None:
    response = api_client.get(CAPTURES_URL)

    assert response.json() == []
    assert response.headers[TOTAL] == "0"


@pytest.mark.parametrize("params", [{"skip": -1}, {"limit": 0}, {"limit": 101}])
def test_recent_captures_reject_invalid_pagination(
    api_client: TestClient, params: dict[str, Any]
) -> None:
    assert api_client.get(CAPTURES_URL, params=params).status_code == 422


# --------------------------------------------------------------------------
# Hooks list total, and efficiency
# --------------------------------------------------------------------------


def test_hooks_list_reports_the_total_in_a_header(api_client: TestClient) -> None:
    for index in range(3):
        make_hook(api_client, name=f"hook {index}")

    response = api_client.get(HOOKS_URL, params={"limit": 2})

    assert len(response.json()) == 2  # the body is still a plain array
    assert response.headers[TOTAL] == "3"


def test_list_queries_never_load_request_bodies(
    api_client: TestClient, database_engine: Engine, hook: dict[str, Any]
) -> None:
    send(api_client, hook, content=b"x" * 5000)
    statements: list[str] = []

    def record(connection: Any, cursor: Any, statement: str, *args: Any) -> None:
        statements.append(statement)

    event.listen(database_engine, "before_cursor_execute", record)
    try:
        assert api_client.get(captures_url(hook)).status_code == 200
        assert api_client.get(CAPTURES_URL).status_code == 200
    finally:
        event.remove(database_engine, "before_cursor_execute", record)

    capture_selects = [s for s in statements if "FROM captures" in s and s.lstrip().startswith("SELECT")]
    assert capture_selects
    for statement in capture_selects:
        assert not re.search(r"captures\.body\b", statement), statement
