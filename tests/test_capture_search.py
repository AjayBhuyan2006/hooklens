"""Advanced request search (GET /api/captures) and event-name extraction."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from app.services.event_extraction import clean_name, extract_event_name, normalize_content_type
from tests.relay_support import Relay, make_hook, send

URL = "/api/captures"


def ids(response) -> list[int]:
    assert response.status_code == 200, response.text
    return [row["id"] for row in response.json()]


def capture(client: TestClient, hook: dict[str, Any], method: str = "POST", **kwargs: Any) -> int:
    response = send(client, hook, method, drain=False, **kwargs)
    assert response.status_code == 200, response.text
    return response.json()["capture_id"]


def backdate(engine: Engine, capture_id: int, when: datetime) -> None:
    with Session(engine) as session:
        session.execute(text("UPDATE captures SET received_at = :t WHERE id = :i"), {"t": when, "i": capture_id})
        session.commit()


def set_ip(engine: Engine, capture_id: int, ip: str) -> None:
    with Session(engine) as session:
        session.execute(text("UPDATE captures SET ip_address = :ip WHERE id = :i"), {"ip": ip, "i": capture_id})
        session.commit()


@pytest.fixture
def hook(api_client: TestClient) -> dict[str, Any]:
    return make_hook(api_client, relay_url=None, name="search")


# ---------------------------------------------------------------- filters


def test_without_filters_everything_of_the_user_is_returned_newest_first(api_client, hook) -> None:
    a = capture(api_client, hook)
    b = capture(api_client, hook, "PUT")
    response = api_client.get(URL)
    assert ids(response) == [b, a]
    assert response.headers["x-total-count"] == "2"


def test_filter_by_one_or_several_methods(api_client, hook) -> None:
    post = capture(api_client, hook)
    put = capture(api_client, hook, "PUT")
    delete = capture(api_client, hook, "DELETE")
    assert ids(api_client.get(URL, params={"method": "put"})) == [put]
    assert set(ids(api_client.get(URL, params=[("method", "POST"), ("method", "DELETE")]))) == {post, delete}


def test_a_malformed_method_is_rejected_and_an_unused_one_matches_nothing(api_client, hook) -> None:
    capture(api_client, hook)
    assert api_client.get(URL, params={"method": "PO$T"}).status_code == 422
    assert api_client.get(URL, params={"method": "x" * 11}).status_code == 422
    assert ids(api_client.get(URL, params={"method": "TELEPORT"})) == []


def test_filter_by_hook(api_client, hook) -> None:
    other = make_hook(api_client, relay_url=None, name="second")
    first = capture(api_client, hook)
    second = capture(api_client, other)
    assert ids(api_client.get(URL, params={"hook_id": hook["id"]})) == [first]
    assert ids(api_client.get(URL, params={"hook_id": other["id"]})) == [second]


def test_filter_by_path_is_a_case_insensitive_substring_and_wildcards_are_literal(api_client, hook) -> None:
    plain = capture(api_client, hook)
    # The stored path is /hook/<token>; search for a part of the token in another case.
    part = hook["token"][2:8].upper()
    assert plain in ids(api_client.get(URL, params={"path": part}))
    assert ids(api_client.get(URL, params={"path": "%"})) == []
    assert ids(api_client.get(URL, params={"path": "\\"})) == []
    # "/hoo_/" would match "/hook/" if _ were a LIKE wildcard; it must be literal.
    assert ids(api_client.get(URL, params={"path": "/hoo_/"})) == []
    assert plain in ids(api_client.get(URL, params={"path": "/hook/"}))
    assert ids(api_client.get(URL, params={"path": "no-such-part"})) == []


def test_ip_filter(api_client, hook, database_engine) -> None:
    first = capture(api_client, hook)
    second = capture(api_client, hook)
    set_ip(database_engine, first, "203.0.113.7")
    set_ip(database_engine, second, "2001:db8::1")
    assert ids(api_client.get(URL, params={"ip": "203.0.113.7"})) == [first]
    assert ids(api_client.get(URL, params={"ip": "2001:0db8:0:0:0:0:0:1"})) == [second]  # same address, other spelling
    assert ids(api_client.get(URL, params={"ip": "203.0.113.8"})) == []


@pytest.mark.parametrize("value", ["not-an-ip", "999.1.1.1", "1.2.3", "' OR 1=1 --"])
def test_an_invalid_ip_is_rejected(api_client, value) -> None:
    assert api_client.get(URL, params={"ip": value}).status_code == 422


def test_filter_by_content_type_ignores_parameters_and_case(api_client, hook) -> None:
    js = capture(api_client, hook, content=b"{}", headers={"Content-Type": "Application/JSON; charset=utf-8"})
    txt = capture(api_client, hook, content=b"hi", headers={"Content-Type": "text/plain"})
    assert ids(api_client.get(URL, params={"content_type": "application/json"})) == [js]
    assert ids(api_client.get(URL, params={"content_type": "TEXT/PLAIN; charset=x"})) == [txt]


def test_filter_by_date_range(api_client, hook, database_engine) -> None:
    now = datetime.now(UTC)
    old = capture(api_client, hook)
    mid = capture(api_client, hook)
    new = capture(api_client, hook)
    backdate(database_engine, old, now - timedelta(days=10))
    backdate(database_engine, mid, now - timedelta(days=5))
    backdate(database_engine, new, now - timedelta(days=1))
    params = {"received_from": (now - timedelta(days=6)).isoformat(), "received_to": (now - timedelta(days=2)).isoformat()}
    assert ids(api_client.get(URL, params=params)) == [mid]
    assert ids(api_client.get(URL, params={"received_from": (now - timedelta(days=6)).isoformat()})) == [new, mid]
    assert ids(api_client.get(URL, params={"received_to": (now - timedelta(days=6)).isoformat()})) == [old]


def test_a_reversed_date_range_is_rejected(api_client) -> None:
    response = api_client.get(URL, params={"received_from": "2026-02-02T00:00:00Z", "received_to": "2026-01-01T00:00:00Z"})
    assert response.status_code == 422


def test_a_date_without_a_zone_is_read_as_utc(api_client, hook, database_engine) -> None:
    cid = capture(api_client, hook)
    backdate(database_engine, cid, datetime(2026, 3, 1, 12, 0, tzinfo=UTC))
    assert ids(api_client.get(URL, params={"received_from": "2026-03-01T11:59:00", "received_to": "2026-03-01T12:01:00"})) == [cid]
    assert ids(api_client.get(URL, params={"received_from": "2026-03-01T12:01:00"})) == []


def test_filter_by_event_name_from_headers_and_json_body(api_client, hook) -> None:
    gh = capture(api_client, hook, content=b"{}", headers={"Content-Type": "application/json", "X-GitHub-Event": "push"})
    body = capture(api_client, hook, json={"type": "invoice.paid", "data": {}})
    capture(api_client, hook, json={"nothing": "here"})
    assert ids(api_client.get(URL, params={"event": "push"})) == [gh]
    assert ids(api_client.get(URL, params={"event": "invoice.paid"})) == [body]
    assert ids(api_client.get(URL, params={"event": "unknown"})) == []


def test_event_name_is_listed_in_the_summary(api_client, hook) -> None:
    capture(api_client, hook, content=b"{}", headers={"X-GitHub-Event": "ping"})
    assert api_client.get(URL).json()[0]["event_name"] == "ping"


def test_filters_combine_with_and(api_client, hook) -> None:
    keep = capture(api_client, hook, "PUT", content=b"{}", headers={"X-GitHub-Event": "push", "Content-Type": "application/json"})
    capture(api_client, hook, "POST", content=b"{}", headers={"X-GitHub-Event": "push", "Content-Type": "application/json"})
    capture(api_client, hook, "PUT", content=b"{}", headers={"X-GitHub-Event": "ping", "Content-Type": "application/json"})
    assert ids(api_client.get(URL, params={"method": "PUT", "event": "push"})) == [keep]


# ------------------------------------------------------- delivery filters


def test_delivery_status_and_response_status_filters(api_client: TestClient, relay: Relay) -> None:
    import httpx

    hook = make_hook(api_client)
    relay.handler = lambda request: httpx.Response(200, text="ok")
    good = send(api_client, hook).json()["capture_id"]
    relay.handler = lambda request: httpx.Response(503, text="down")
    bad = send(api_client, hook).json()["capture_id"]
    queued = send(api_client, hook, drain=False).json()["capture_id"]

    assert ids(api_client.get(URL, params={"delivery_status": "success"})) == [good]
    assert ids(api_client.get(URL, params={"delivery_status": "failed"})) == [bad]
    assert ids(api_client.get(URL, params={"delivery_status": "pending"})) == [queued]
    assert ids(api_client.get(URL, params={"response_status": 503})) == [bad]
    assert ids(api_client.get(URL, params={"response_status": 200})) == [good]
    assert ids(api_client.get(URL, params={"response_status": 404})) == []


def test_delivery_status_none_means_no_delivery_job(api_client: TestClient, relay: Relay) -> None:
    plain = make_hook(api_client, relay_url=None, name="plain")
    relayed = make_hook(api_client)
    no_job = send(api_client, plain).json()["capture_id"]
    send(api_client, relayed)
    assert ids(api_client.get(URL, params={"delivery_status": "none"})) == [no_job]


def test_delivery_status_follows_the_newest_job_only(api_client: TestClient, relay: Relay) -> None:
    import httpx

    hook = make_hook(api_client)
    relay.handler = lambda request: httpx.Response(500, text="no")
    cid = send(api_client, hook).json()["capture_id"]
    assert ids(api_client.get(URL, params={"delivery_status": "failed"})) == [cid]
    relay.handler = lambda request: httpx.Response(200, text="ok")
    assert api_client.post(f"/api/hooks/{hook['id']}/captures/{cid}/replay").status_code == 202
    relay.drain()
    assert ids(api_client.get(URL, params={"delivery_status": "failed"})) == []
    assert ids(api_client.get(URL, params={"delivery_status": "success"})) == [cid]


@pytest.mark.parametrize("params", [{"delivery_status": "weird"}, {"response_status": 99}, {"response_status": 600}])
def test_invalid_delivery_filters_are_rejected(api_client, params) -> None:
    assert api_client.get(URL, params=params).status_code == 422


# -------------------------------------------------- sorting, pagination


def test_sorting_by_received_time_both_ways(api_client, hook, database_engine) -> None:
    now = datetime.now(UTC)
    a, b, c = (capture(api_client, hook) for _ in range(3))
    backdate(database_engine, a, now - timedelta(hours=1))
    backdate(database_engine, b, now - timedelta(hours=3))
    backdate(database_engine, c, now - timedelta(hours=2))
    assert ids(api_client.get(URL, params={"sort": "received_desc"})) == [a, c, b]
    assert ids(api_client.get(URL, params={"sort": "received_asc"})) == [b, c, a]
    assert api_client.get(URL, params={"sort": "name"}).status_code == 422


def test_pagination_has_no_gaps_or_overlaps_even_with_equal_timestamps(api_client, hook, database_engine) -> None:
    created = [capture(api_client, hook) for _ in range(7)]
    same = datetime(2026, 1, 1, tzinfo=UTC)
    with Session(database_engine) as session:
        session.execute(text("UPDATE captures SET received_at = :t"), {"t": same})
        session.commit()
    seen: list[int] = []
    for skip in (0, 3, 6):
        response = api_client.get(URL, params={"skip": skip, "limit": 3})
        assert response.headers["x-total-count"] == "7"
        seen += ids(response)
    assert sorted(seen) == sorted(created)
    assert len(set(seen)) == 7


def test_total_count_reflects_the_filters_not_the_page(api_client, hook) -> None:
    for _ in range(4):
        capture(api_client, hook, "PUT")
    capture(api_client, hook, "POST")
    response = api_client.get(URL, params={"method": "PUT", "limit": 2})
    assert len(response.json()) == 2
    assert response.headers["x-total-count"] == "4"


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 101}, {"skip": -1}])
def test_pagination_limits_are_validated(api_client, params) -> None:
    assert api_client.get(URL, params=params).status_code == 422


def test_summaries_do_not_contain_bodies_or_headers(api_client, hook) -> None:
    capture(api_client, hook, content=b"top-secret-body", headers={"X-Thing": "1"})
    row = api_client.get(URL).json()[0]
    assert "body" not in row and "headers" not in row
    assert "top-secret-body" not in str(row)


# -------------------------------------------------------------- ownership


def test_other_users_captures_never_appear_in_any_filter(api_client, other_client, hook) -> None:
    mine = capture(api_client, hook, content=b"{}", headers={"X-GitHub-Event": "push", "Content-Type": "application/json"})
    foreign_hook = make_hook(other_client, relay_url=None, name="theirs")
    theirs = capture(other_client, foreign_hook, content=b"{}", headers={"X-GitHub-Event": "push", "Content-Type": "application/json"})

    assert ids(api_client.get(URL)) == [mine]
    assert ids(api_client.get(URL, params={"event": "push"})) == [mine]
    assert ids(api_client.get(URL, params={"hook_id": foreign_hook["id"]})) == []
    assert api_client.get(URL).headers["x-total-count"] == "1"
    assert ids(other_client.get(URL)) == [theirs]


def test_search_requires_a_signed_in_user(anonymous_client) -> None:
    assert anonymous_client.get(URL).status_code == 401


def test_the_search_makes_a_constant_number_of_queries(api_client, hook, database_engine) -> None:
    """No N+1: the number of SQL statements does not grow with the number of rows."""
    from sqlalchemy import event

    def statements() -> int:
        seen: list[str] = []

        def listener(conn, cursor, statement, *args):
            seen.append(statement)

        event.listen(database_engine, "before_cursor_execute", listener)
        try:
            assert api_client.get(URL, params={"limit": 50}).status_code == 200
        finally:
            event.remove(database_engine, "before_cursor_execute", listener)
        return len(seen)

    for _ in range(2):
        capture(api_client, hook)
    few = statements()
    for _ in range(20):
        capture(api_client, hook)
    assert statements() == few


# ------------------------------------------------------ event extraction


def test_extract_event_name_prefers_headers_and_reads_json_bodies() -> None:
    assert extract_event_name({"x-github-event": "push"}, "application/json", b"{}") == "push"
    assert extract_event_name({}, "application/json; charset=utf-8", b'{"type": "charge.succeeded"}') == "charge.succeeded"
    assert extract_event_name({"x-github-event": "push"}, "application/json", b'{"type": "other"}') == "push"


@pytest.mark.parametrize(
    "headers,body,ctype",
    [
        ({}, b'{"type": "x"}', "text/plain"),  # only JSON bodies are read
        ({}, b'{"type": 5}', "application/json"),  # not a string
        ({}, b'{"type": {"a": 1}}', "application/json"),
        ({}, b'["type"]', "application/json"),
        ({}, b"not json", "application/json"),
        ({}, b"", "application/json"),
        ({}, b'{"data": {"type": "nested"}}', "application/json"),  # only top-level fields
        ({"x-github-event": "   "}, b"", None),
    ],
)
def test_extract_event_name_returns_none_when_not_reliable(headers, body, ctype) -> None:
    assert extract_event_name(headers, ctype, body) is None


def test_event_names_are_cleaned_and_bounded() -> None:
    assert clean_name("  push \n") == "push"
    assert clean_name("x" * 500) is None or len(clean_name("x" * 500)) <= 100
    assert clean_name("bad\x00name") is None or "\x00" not in clean_name("bad\x00name")


def test_normalize_content_type() -> None:
    assert normalize_content_type("Application/JSON; charset=utf-8") == "application/json"
    assert normalize_content_type(None) is None
    assert normalize_content_type("   ") is None
