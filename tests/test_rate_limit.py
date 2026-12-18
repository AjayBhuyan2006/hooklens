"""Phase 8: rate limiting (counters in PostgreSQL, HTTP 429)."""

import threading
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlmodel import Session, select

from app.models import RateLimitCounter
from app.services import rate_limiter
from app.services.rate_limiter import Limit, RateLimitExceededError
from tests.conftest import OWNER_EMAIL, OWNER_PASSWORD
from tests.relay_support import make_hook, send

DAY = 86400  # a window this long cannot roll over in the middle of a test
NOON = datetime(2030, 1, 1, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def limited(override_settings):
    """Switch limiting on with small limits."""

    def apply(**limits: str):
        return override_settings(rate_limit_enabled=True, **limits)

    return apply


def counters(engine: Engine) -> list[RateLimitCounter]:
    with Session(engine) as session:
        return list(session.exec(select(RateLimitCounter)).all())


# --------------------------------------------------------------------------
# The counter
# --------------------------------------------------------------------------


def test_requests_over_the_limit_are_refused_with_a_retry_time(clean_database: Engine) -> None:
    with Session(clean_database) as session:
        limit = Limit(3, 60)
        remaining = [rate_limiter.hit(session, key="k", limit=limit, now=NOON) for _ in range(3)]
        with pytest.raises(RateLimitExceededError) as caught:
            rate_limiter.hit(session, key="k", limit=limit, now=NOON + timedelta(seconds=20))

    assert remaining == [2, 1, 0]
    assert caught.value.retry_after == 40  # the window ends at 12:01:00


def test_a_new_window_starts_a_new_count(clean_database: Engine) -> None:
    with Session(clean_database) as session:
        limit = Limit(1, 60)
        rate_limiter.hit(session, key="k", limit=limit, now=NOON)
        with pytest.raises(RateLimitExceededError):
            rate_limiter.hit(session, key="k", limit=limit, now=NOON + timedelta(seconds=59))

        assert rate_limiter.hit(session, key="k", limit=limit, now=NOON + timedelta(seconds=60)) == 0


def test_keys_are_counted_separately(clean_database: Engine) -> None:
    with Session(clean_database) as session:
        limit = Limit(1, 60)
        rate_limiter.hit(session, key="a", limit=limit, now=NOON)

        assert rate_limiter.hit(session, key="b", limit=limit, now=NOON) == 0


def test_parallel_requests_cannot_exceed_the_limit(clean_database: Engine) -> None:
    """The count is one atomic SQL statement, so racing requests cannot all pass."""
    limit = Limit(5, DAY)
    results: list[bool] = []
    barrier = threading.Barrier(20)

    def worker() -> None:
        with Session(clean_database) as session:
            barrier.wait()
            try:
                rate_limiter.hit(session, key="race", limit=limit, now=NOON)
                results.append(True)
            except RateLimitExceededError:
                results.append(False)

    threads = [threading.Thread(target=worker) for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert results.count(True) == 5 and results.count(False) == 15


def test_old_windows_are_cleaned_up(clean_database: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rate_limiter, "CLEANUP_PROBABILITY", 1.0)
    with Session(clean_database) as session:
        rate_limiter.hit(session, key="old", limit=Limit(5, 60), now=NOON - timedelta(days=5))
        rate_limiter.hit(session, key="new", limit=Limit(5, 60), now=NOON)

    assert [c.key for c in counters(clean_database)] == ["new"]


def test_a_day_long_window_is_not_cleaned_up_while_it_is_in_use(
    clean_database: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rate_limiter, "CLEANUP_PROBABILITY", 1.0)
    limit = Limit(2, DAY)
    with Session(clean_database) as session:
        late = NOON + timedelta(hours=11)  # 23:00, the window began at 00:00
        rate_limiter.hit(session, key="k", limit=limit, now=NOON)
        rate_limiter.hit(session, key="k", limit=limit, now=late)
        with pytest.raises(RateLimitExceededError):
            rate_limiter.hit(session, key="k", limit=limit, now=late)


def test_a_malformed_limit_is_rejected_at_startup(override_settings) -> None:
    from pydantic import ValidationError

    from app.core.config import Settings

    for bad in ("", "10", "10/0", "abc/60", "-1/60", "10/60/1", "5/86401"):
        with pytest.raises(ValidationError):
            Settings(rate_limit_login_ip=bad, postgres_user="u", postgres_password="p", postgres_db="d")


# --------------------------------------------------------------------------
# Endpoints
# --------------------------------------------------------------------------


def test_repeated_logins_from_one_address_get_429(anonymous_client: TestClient, limited) -> None:
    limited(rate_limit_login_ip=f"3/{DAY}", rate_limit_login_email=f"100/{DAY}")
    body = {"email": "nobody@example.com", "password": "whatever password"}

    codes = [anonymous_client.post("/api/auth/login", json=body).status_code for _ in range(5)]
    refused = anonymous_client.post("/api/auth/login", json=body)

    assert codes == [401, 401, 401, 429, 429]
    assert refused.headers["retry-after"].isdigit() and int(refused.headers["retry-after"]) >= 1
    assert refused.json()["retry_after"] == int(refused.headers["retry-after"])


def test_guessing_one_accounts_password_is_limited_across_addresses(
    api_client: TestClient, limited
) -> None:
    limited(rate_limit_login_ip=f"1000/{DAY}", rate_limit_login_email=f"3/{DAY}")
    attacker = TestClient(api_client.app, headers=dict(api_client.headers))

    wrong = [
        attacker.post("/api/auth/login", json={"email": OWNER_EMAIL, "password": f"guess number {i}"}).status_code
        for i in range(4)
    ]
    # Even the right password is refused while the account is being hammered.
    right = attacker.post("/api/auth/login", json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD})

    assert wrong == [401, 401, 401, 429]
    assert right.status_code == 429


def test_the_email_limit_ignores_letter_case_and_spaces(anonymous_client: TestClient, limited) -> None:
    limited(rate_limit_login_ip=f"1000/{DAY}", rate_limit_login_email=f"2/{DAY}")
    variants = ["a@example.com", "A@EXAMPLE.COM", " a@example.com "]

    codes = [anonymous_client.post("/api/auth/login", json={"email": v, "password": "irrelevant pw"}).status_code for v in variants]

    assert codes == [401, 401, 429]


def test_registration_is_limited(anonymous_client: TestClient, limited) -> None:
    limited(rate_limit_register_ip=f"2/{DAY}")

    codes = [
        anonymous_client.post("/api/auth/register", json={"email": f"u{i}@example.com", "password": OWNER_PASSWORD}).status_code
        for i in range(4)
    ]

    assert codes == [201, 201, 429, 429]


def test_counter_keys_do_not_contain_emails_or_tokens(
    anonymous_client: TestClient, limited, clean_database: Engine
) -> None:
    limited(rate_limit_login_email=f"50/{DAY}")
    anonymous_client.post("/api/auth/login", json={"email": "secret.person@example.com", "password": "pw pw pw pw pw"})

    keys = [c.key for c in counters(clean_database)]

    assert keys and all("secret.person" not in key and "@" not in key for key in keys)


def test_webhooks_are_limited_per_hook(api_client: TestClient, limited, clean_database: Engine) -> None:
    limited(rate_limit_webhook=f"3/{DAY}")
    busy = make_hook(api_client, relay_url=None)
    quiet = make_hook(api_client, relay_url=None)

    busy_codes = [api_client.post(f"/hook/{busy['token']}", json={}).status_code for _ in range(5)]
    quiet_code = api_client.post(f"/hook/{quiet['token']}", json={}).status_code

    assert busy_codes == [200, 200, 200, 429, 429]
    assert quiet_code == 200  # one noisy sender does not block another hook
    assert busy["token"] not in " ".join(c.key for c in counters(clean_database))


def test_a_refused_webhook_is_not_captured(api_client: TestClient, limited) -> None:
    limited(rate_limit_webhook=f"1/{DAY}")
    hook = make_hook(api_client, relay_url=None)
    api_client.post(f"/hook/{hook['token']}", json={})

    refused = api_client.post(f"/hook/{hook['token']}", json={})

    assert refused.status_code == 429
    assert len(api_client.get(f"/api/hooks/{hook['id']}/captures").json()) == 1


def test_guessed_tokens_create_no_counters(anonymous_client: TestClient, limited, clean_database: Engine) -> None:
    limited(rate_limit_webhook=f"1/{DAY}")

    codes = [anonymous_client.post(f"/hook/guess{i}", json={}).status_code for i in range(5)]

    assert codes == [404] * 5  # never 429, so a scanner learns nothing from the limiter
    assert counters(clean_database) == []  # and cannot fill the table with junk


def test_replays_are_limited_per_user(api_client: TestClient, other_client: TestClient, relay, limited) -> None:
    limited(rate_limit_replay=f"2/{DAY}")
    hook = make_hook(api_client)
    capture_id = send(api_client, hook, json={}).json()["capture_id"]
    url = f"/api/hooks/{hook['id']}/captures/{capture_id}/replay"

    codes = []
    for _ in range(4):
        codes.append(api_client.post(url).status_code)
        relay.drain()  # a replay is refused with 409 while another is still waiting

    assert codes == [202, 202, 429, 429]
    # Another user's allowance is separate.
    other_hook = make_hook(other_client)
    other_capture = send(other_client, other_hook, json={}).json()["capture_id"]
    assert other_client.post(f"/api/hooks/{other_hook['id']}/captures/{other_capture}/replay").status_code == 202


def test_sensitive_hook_actions_are_limited_per_user(api_client: TestClient, limited) -> None:
    limited(rate_limit_sensitive=f"3/{DAY}")

    codes = [api_client.post("/api/hooks", json={"name": f"h{i}"}).status_code for i in range(5)]

    assert codes == [201, 201, 201, 429, 429]


def test_with_the_flag_off_nothing_is_counted(api_client: TestClient, clean_database: Engine) -> None:
    for _ in range(5):
        api_client.post("/api/auth/login", json={"email": "x@example.com", "password": "pw pw pw pw pw"})

    assert counters(clean_database) == []


# --------------------------------------------------------------------------
# Who counts as "the same caller"
# --------------------------------------------------------------------------


def test_forwarded_headers_cannot_be_used_to_dodge_the_limit_by_default(
    anonymous_client: TestClient, limited
) -> None:
    limited(rate_limit_login_ip=f"2/{DAY}", rate_limit_login_email=f"1000/{DAY}")
    body = {"email": "nobody@example.com", "password": "whatever password"}

    codes = [
        anonymous_client.post("/api/auth/login", json=body, headers={"X-Forwarded-For": f"203.0.113.{i}"}).status_code
        for i in range(4)
    ]

    assert codes == [401, 401, 429, 429]  # trusted_proxy_hops=0: the header is ignored


def test_behind_one_trusted_proxy_the_proxys_entry_is_used(anonymous_client: TestClient, limited) -> None:
    limited(rate_limit_login_ip=f"2/{DAY}", rate_limit_login_email=f"1000/{DAY}", trusted_proxy_hops=1)
    body = {"email": "nobody@example.com", "password": "whatever password"}

    def attempt(client_supplied: str, real: str) -> int:
        # The proxy appends the address it saw, so the real client is the LAST entry.
        header = f"{client_supplied}, {real}"
        return anonymous_client.post("/api/auth/login", json=body, headers={"X-Forwarded-For": header}).status_code

    # The same real address with different forged leading entries is one caller...
    first, second, third = attempt("1.1.1.1", "198.51.100.7"), attempt("2.2.2.2", "198.51.100.7"), attempt("3.3.3.3", "198.51.100.7")
    # ...and a different real address is another.
    other = attempt("1.1.1.1", "198.51.100.8")

    assert (first, second, third, other) == (401, 401, 429, 401)
