"""Dashboard analytics: calculations, date ranges, empty data, time zones, ownership."""

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from tests.relay_support import Relay, make_hook, send

URL = "/api/analytics/overview"


def overview(client: TestClient, **params: Any) -> dict[str, Any]:
    response = client.get(URL, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def put_at(engine: Engine, capture_id: int, when: datetime) -> None:
    """Move a capture, and the delivery jobs that belong to it, to a point in time."""
    with Session(engine) as session:
        session.execute(text("UPDATE captures SET received_at = :t WHERE id = :i"), {"t": when, "i": capture_id})
        session.execute(
            text("UPDATE delivery_jobs SET created_at = :t, updated_at = :t WHERE capture_id = :i"),
            {"t": when, "i": capture_id},
        )
        session.commit()


# ------------------------------------------------------------ empty dataset


def test_a_new_account_gets_zeros_and_no_fake_numbers(api_client: TestClient) -> None:
    data = overview(api_client)
    assert data["total_hooks"] == 0 and data["active_hooks"] == 0
    assert data["total_captures"] == 0
    assert data["deliveries"] == {"completed": 0, "failed": 0, "pending": 0, "success_rate": None}
    assert data["top_hooks"] == [] and data["methods"] == [] and data["recent_failures"] == []
    assert all(point["count"] == 0 for point in data["volume"])
    assert len(data["volume"]) > 0  # the empty chart still has its time axis


def test_success_rate_is_null_until_a_delivery_has_finished(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    send(api_client, hook, drain=False)
    data = overview(api_client)
    assert data["deliveries"]["pending"] == 1
    assert data["deliveries"]["success_rate"] is None  # not 0 %, which would claim failure


# -------------------------------------------------------------- calculations


def test_totals_delivery_outcomes_and_success_rate(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    quiet = make_hook(api_client, relay_url=None, name="quiet")
    api_client.patch(f"/api/hooks/{quiet['id']}", json={"is_active": False})
    relay.handler = lambda request: httpx.Response(200)
    for _ in range(3):
        send(api_client, hook)
    relay.handler = lambda request: httpx.Response(500)
    send(api_client, hook)
    send(api_client, hook, drain=False)

    data = overview(api_client)
    assert data["total_hooks"] == 2 and data["active_hooks"] == 1
    assert data["total_captures"] == 5
    assert data["deliveries"] == {"completed": 3, "failed": 1, "pending": 1, "success_rate": 0.75}


def test_methods_top_hooks_and_recent_failures(api_client: TestClient, relay: Relay) -> None:
    a = make_hook(api_client, name="alpha")
    b = make_hook(api_client, relay_url=None, name="beta")
    relay.handler = lambda request: httpx.Response(502, text="bad gateway")
    send(api_client, a, "POST")
    send(api_client, a, "POST")
    send(api_client, a, "PUT")
    send(api_client, b, "GET")

    data = overview(api_client)
    assert {m["method"]: m["count"] for m in data["methods"]} == {"POST": 2, "PUT": 1, "GET": 1}
    assert data["methods"][0] == {"method": "POST", "count": 2}  # biggest first
    assert [(h["name"], h["count"]) for h in data["top_hooks"]] == [("alpha", 3), ("beta", 1)]
    failures = data["recent_failures"]
    assert len(failures) == 3
    assert failures[0]["last_response_status_code"] == 502 and failures[0]["hook_name"] == "alpha"
    assert failures[0]["attempts"] == 1


def test_top_hooks_are_limited_to_five(api_client: TestClient) -> None:
    for i in range(7):
        send(api_client, make_hook(api_client, relay_url=None, name=f"h{i}"), drain=False)
    assert len(overview(api_client)["top_hooks"]) == 5


def test_recent_failures_are_limited_and_newest_first(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client)
    relay.handler = lambda request: httpx.Response(500)
    for _ in range(12):
        send(api_client, hook)
    failures = overview(api_client)["recent_failures"]
    assert len(failures) == 10
    assert [f["job_id"] for f in failures] == sorted((f["job_id"] for f in failures), reverse=True)


# ------------------------------------------------------------------- ranges


def test_the_date_range_limits_captures_methods_and_deliveries(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    hook = make_hook(api_client)
    now = datetime.now(UTC).replace(microsecond=0)
    relay.handler = lambda request: httpx.Response(200)
    old = send(api_client, hook, "DELETE").json()["capture_id"]
    recent = send(api_client, hook, "POST").json()["capture_id"]
    put_at(database_engine, old, now - timedelta(days=20))
    put_at(database_engine, recent, now - timedelta(days=2))

    week = overview(api_client, start=(now - timedelta(days=7)).isoformat(), end=now.isoformat())
    assert week["total_captures"] == 1
    assert [m["method"] for m in week["methods"]] == ["POST"]
    assert week["deliveries"]["completed"] == 1

    month = overview(api_client, start=(now - timedelta(days=30)).isoformat(), end=now.isoformat())
    assert month["total_captures"] == 2
    assert month["deliveries"]["completed"] == 2
    # Hook counts are about the account today, not about the range.
    assert week["total_hooks"] == month["total_hooks"] == 1


def test_volume_is_hourly_for_short_ranges_and_daily_for_long_ones_and_zero_filled(
    api_client: TestClient, database_engine: Engine
) -> None:
    hook = make_hook(api_client, relay_url=None)
    now = datetime(2026, 6, 15, 12, 30, tzinfo=UTC)
    cid = send(api_client, hook, drain=False).json()["capture_id"]
    put_at(database_engine, cid, datetime(2026, 6, 15, 10, 15, tzinfo=UTC))

    short = overview(api_client, start=(now - timedelta(hours=24)).isoformat(), end=now.isoformat())
    assert short["range"]["bucket"] == "hour"
    assert len(short["volume"]) in (24, 25)
    assert sum(p["count"] for p in short["volume"]) == 1
    assert next(p for p in short["volume"] if p["count"] == 1)["bucket"] == "2026-06-15T10:00:00"

    longer = overview(api_client, start=(now - timedelta(days=10)).isoformat(), end=now.isoformat())
    assert longer["range"]["bucket"] == "day"
    assert len(longer["volume"]) in (10, 11)
    assert next(p for p in longer["volume"] if p["count"] == 1)["bucket"] == "2026-06-15T00:00:00"
    assert sum(1 for p in longer["volume"] if p["count"] == 0) == len(longer["volume"]) - 1


def test_days_are_cut_in_the_requested_time_zone(api_client: TestClient, database_engine: Engine) -> None:
    hook = make_hook(api_client, relay_url=None)
    cid = send(api_client, hook, drain=False).json()["capture_id"]
    put_at(database_engine, cid, datetime(2026, 6, 15, 20, 0, tzinfo=UTC))  # 01:30 next day in India
    window = {"start": "2026-06-10T00:00:00Z", "end": "2026-06-20T00:00:00Z"}
    utc_day = next(p for p in overview(api_client, timezone="UTC", **window)["volume"] if p["count"])
    india_day = next(p for p in overview(api_client, timezone="Asia/Kolkata", **window)["volume"] if p["count"])
    assert utc_day["bucket"] == "2026-06-15T00:00:00"
    assert india_day["bucket"] == "2026-06-16T00:00:00"


def test_a_single_hook_can_be_selected(api_client: TestClient) -> None:
    a = make_hook(api_client, relay_url=None, name="a")
    b = make_hook(api_client, relay_url=None, name="b")
    send(api_client, a, drain=False)
    send(api_client, b, drain=False)
    send(api_client, b, drain=False)
    assert overview(api_client, hook_id=a["id"])["total_captures"] == 1
    assert overview(api_client, hook_id=b["id"])["total_captures"] == 2
    assert overview(api_client)["total_captures"] == 3


@pytest.mark.parametrize(
    "params,code",
    [
        ({"start": "2026-06-10T00:00:00Z", "end": "2026-06-01T00:00:00Z"}, "bad_range"),
        ({"start": "2024-01-01T00:00:00Z", "end": "2026-06-01T00:00:00Z"}, "range_too_long"),
        ({"timezone": "Mars/Olympus"}, "bad_timezone"),
    ],
)
def test_invalid_ranges_and_time_zones_are_rejected(api_client: TestClient, params, code) -> None:
    response = api_client.get(URL, params=params)
    assert response.status_code == 422
    assert response.json()["code"] == code


def test_a_malformed_timezone_string_is_rejected_by_validation(api_client: TestClient) -> None:
    assert api_client.get(URL, params={"timezone": "../../etc/passwd"}).status_code == 422
    assert api_client.get(URL, params={"hook_id": 0}).status_code == 422


# ---------------------------------------------------------------- ownership


def test_analytics_never_include_other_users_data(api_client, other_client, relay: Relay) -> None:
    mine = make_hook(api_client, relay_url=None, name="mine")
    theirs = make_hook(other_client, name="theirs")
    send(api_client, mine, drain=False)
    relay.handler = lambda request: httpx.Response(500)
    for _ in range(3):
        send(other_client, theirs)

    mine_view = overview(api_client)
    assert mine_view["total_hooks"] == 1
    assert mine_view["total_captures"] == 1
    assert mine_view["deliveries"] == {"completed": 0, "failed": 0, "pending": 0, "success_rate": None}
    assert [h["name"] for h in mine_view["top_hooks"]] == ["mine"]
    assert mine_view["recent_failures"] == []
    assert overview(other_client)["deliveries"]["failed"] == 3


def test_asking_for_another_users_hook_is_a_404(api_client, other_client) -> None:
    theirs = make_hook(other_client, relay_url=None)
    assert api_client.get(URL, params={"hook_id": theirs["id"]}).status_code == 404
    assert api_client.get(URL, params={"hook_id": 99999}).status_code == 404


def test_analytics_require_sign_in(anonymous_client) -> None:
    assert anonymous_client.get(URL).status_code == 401


def test_analytics_run_a_fixed_number_of_queries_whatever_the_data_size(
    api_client: TestClient, database_engine: Engine
) -> None:
    from sqlalchemy import event

    def statements() -> int:
        seen: list[str] = []
        listener = lambda conn, cursor, statement, *a: seen.append(statement)  # noqa: E731
        event.listen(database_engine, "before_cursor_execute", listener)
        try:
            assert api_client.get(URL).status_code == 200
        finally:
            event.remove(database_engine, "before_cursor_execute", listener)
        return len(seen)

    hook = make_hook(api_client, relay_url=None)
    send(api_client, hook, drain=False)
    few = statements()
    for _ in range(30):
        send(api_client, hook, drain=False)
    assert statements() == few
