"""Phase 8: HMAC-SHA256 verification of incoming webhooks.

HookLens format: X-HookLens-Signature: sha256=<hex of HMAC-SHA256(secret, raw body)>.
"""

import hmac
import logging
from hashlib import sha256
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlmodel import Session, select

from app.models import Capture, Hook
from app.services import signature_service
from tests.relay_support import Relay, make_hook

HEADER = "X-HookLens-Signature"
BODY = b'{"event":"payment.succeeded","amount":4200}'


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, sha256).hexdigest()


def protected_hook(client: TestClient, relay: Relay, **extra: Any) -> tuple[dict, str]:
    """A hook with a generated secret and verification switched on."""
    hook = make_hook(client, relay_url=None, **extra)
    secret = client.put(f"/api/hooks/{hook['id']}/signing-secret").json()["signing_secret"]
    on = client.patch(f"/api/hooks/{hook['id']}", json={"signature_required": True})
    assert on.status_code == 200, on.text
    return hook, secret


def post(client: TestClient, hook: dict, body: bytes = BODY, signature: str | None = None, **kw):
    headers = dict(kw.pop("headers", {}))
    if signature is not None:
        headers[HEADER] = signature
    return client.post(f"/hook/{hook['token']}", content=body, headers=headers, **kw)


def capture_count(engine: Engine) -> int:
    with Session(engine) as session:
        return len(session.exec(select(Capture)).all())


# --------------------------------------------------------------------------
# The algorithm itself
# --------------------------------------------------------------------------


def test_known_hmac_vector() -> None:
    # The widely published example for HMAC-SHA256 (key "key", the quick brown fox).
    expected = "f7bc83f430538424b13298e6aa6fb143ef4d59a14946175997479dbc2d1a3cd8"

    assert signature_service.compute_signature("key", b"The quick brown fox jumps over the lazy dog") == (
        "sha256=" + expected
    )


def test_verification_uses_a_constant_time_comparison(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []
    real = hmac.compare_digest
    monkeypatch.setattr(
        signature_service.hmac, "compare_digest", lambda a, b: calls.append((a, b)) or real(a, b)
    )

    signature_service.verify("s3cret-value-123456", BODY, [sign("s3cret-value-123456", BODY)])

    assert len(calls) == 1


@pytest.mark.parametrize(
    "value, code",
    [
        ([], "signature_missing"),
        ([""], "signature_missing"),
        (["   "], "signature_missing"),
        (["abcdef"], "signature_malformed"),
        (["sha1=" + "a" * 40], "signature_malformed"),
        (["sha256="], "signature_malformed"),
        (["sha256=" + "a" * 63], "signature_malformed"),
        (["sha256=" + "a" * 65], "signature_malformed"),
        (["sha256=" + "z" * 64], "signature_malformed"),
        (["SHA256=" + "a" * 64], "signature_malformed"),
        (["sha256=" + "a" * 64, "sha256=" + "b" * 64], "signature_malformed"),
        (["sha256=" + "a" * 64], "signature_invalid"),
    ],
)
def test_verify_classifies_bad_headers(value: list[str], code: str) -> None:
    with pytest.raises(signature_service.SignatureError) as caught:
        signature_service.verify("s3cret-value-123456", BODY, value)

    assert caught.value.code == code


def test_uppercase_hex_digits_are_accepted() -> None:
    value = sign("s3cret-value-123456", BODY)
    upper = "sha256=" + value[len("sha256=") :].upper()

    signature_service.verify("s3cret-value-123456", BODY, [upper])  # does not raise


def test_generated_secrets_are_long_and_different() -> None:
    first, second = signature_service.generate_secret(), signature_service.generate_secret()

    assert first != second and first.startswith("whsec_") and len(first) >= 40


# --------------------------------------------------------------------------
# Managing the secret
# --------------------------------------------------------------------------


def test_the_secret_is_shown_once_and_stored_encrypted(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    hook = make_hook(api_client, relay_url=None)

    response = api_client.put(f"/api/hooks/{hook['id']}/signing-secret")

    assert response.status_code == 200
    secret = response.json()["signing_secret"]
    assert secret.startswith("whsec_")
    assert response.json()["hook"]["has_signing_secret"] is True
    # Every later read only says that a secret exists.
    for url in ("/api/hooks", f"/api/hooks/{hook['id']}"):
        text = api_client.get(url).text
        assert secret not in text and "signing_secret_encrypted" not in text
    with Session(database_engine) as session:
        stored = session.get(Hook, hook["id"]).signing_secret_encrypted
    assert stored and secret not in stored  # ciphertext, not the secret


def test_rotation_replaces_the_secret_immediately(api_client: TestClient, relay: Relay) -> None:
    hook, old_secret = protected_hook(api_client, relay)
    assert post(api_client, hook, signature=sign(old_secret, BODY)).status_code == 200

    new_secret = api_client.put(f"/api/hooks/{hook['id']}/signing-secret").json()["signing_secret"]

    assert new_secret != old_secret
    assert post(api_client, hook, signature=sign(old_secret, BODY)).status_code == 401
    assert post(api_client, hook, signature=sign(new_secret, BODY)).status_code == 200


def test_you_can_supply_your_own_secret(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client, relay_url=None)
    mine = "my-own-signing-secret-1234"

    response = api_client.put(f"/api/hooks/{hook['id']}/signing-secret", json={"secret": mine})

    assert response.status_code == 200
    assert response.json()["signing_secret"] is None  # you already know it
    api_client.patch(f"/api/hooks/{hook['id']}", json={"signature_required": True})
    assert post(api_client, hook, signature=sign(mine, BODY)).status_code == 200


@pytest.mark.parametrize("secret", ["abc123", " " * 20, "x" * 257])
def test_unacceptable_supplied_secrets_are_rejected_without_echo(
    api_client: TestClient, relay: Relay, secret: str
) -> None:
    hook = make_hook(api_client, relay_url=None)

    response = api_client.put(f"/api/hooks/{hook['id']}/signing-secret", json={"secret": secret})

    assert response.status_code == 422
    assert secret.strip() == "" or secret not in response.text  # never echoed back


def test_without_an_encryption_key_the_server_refuses_to_store_a_secret(api_client: TestClient) -> None:
    hook = make_hook(api_client, relay_url=None)  # no `relay` fixture: RELAY_SECRET_KEY is empty

    response = api_client.put(f"/api/hooks/{hook['id']}/signing-secret")

    assert response.status_code == 409
    assert "RELAY_SECRET_KEY" in response.json()["detail"]


def test_verification_cannot_be_turned_on_without_a_secret(api_client: TestClient, relay: Relay) -> None:
    hook = make_hook(api_client, relay_url=None)

    response = api_client.patch(f"/api/hooks/{hook['id']}", json={"signature_required": True})

    assert response.status_code == 409
    assert response.json()["code"] == "no_signing_secret"


def test_removing_the_secret_turns_verification_off(api_client: TestClient, relay: Relay) -> None:
    hook, _ = protected_hook(api_client, relay)

    removed = api_client.delete(f"/api/hooks/{hook['id']}/signing-secret").json()

    assert removed["has_signing_secret"] is False and removed["signature_required"] is False
    assert post(api_client, hook).status_code == 200  # unsigned requests are accepted again


def test_verification_is_off_by_default_and_per_hook(api_client: TestClient, relay: Relay) -> None:
    plain = make_hook(api_client, relay_url=None)
    protected, _ = protected_hook(api_client, relay)

    assert post(api_client, plain).status_code == 200
    assert post(api_client, protected).status_code == 401


# --------------------------------------------------------------------------
# Verifying incoming webhooks
# --------------------------------------------------------------------------


def test_a_valid_signature_is_accepted_and_captured(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    hook, secret = protected_hook(api_client, relay)

    response = post(api_client, hook, signature=sign(secret, BODY))

    assert response.status_code == 200
    assert capture_count(database_engine) == 1


def test_a_missing_signature_is_rejected_and_not_captured(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    hook, _ = protected_hook(api_client, relay)

    response = post(api_client, hook)

    assert response.status_code == 401
    assert response.json()["code"] == "signature_missing"
    assert capture_count(database_engine) == 0


@pytest.mark.parametrize(
    "value, code",
    [
        ("sha256=nothex", "signature_malformed"),
        ("md5=" + "a" * 32, "signature_malformed"),
        ("sha256=" + "0" * 64, "signature_invalid"),
    ],
)
def test_bad_signatures_are_rejected(
    api_client: TestClient, relay: Relay, database_engine: Engine, value: str, code: str
) -> None:
    hook, _ = protected_hook(api_client, relay)

    response = post(api_client, hook, signature=value)

    assert response.status_code == 401
    assert response.json() == {"detail": signature_service.MESSAGES[code], "code": code}
    assert capture_count(database_engine) == 0


def test_the_signature_covers_the_exact_raw_bytes(api_client: TestClient, relay: Relay) -> None:
    hook, secret = protected_hook(api_client, relay)
    signature = sign(secret, BODY)

    # Same JSON, different bytes (extra space): must fail. Parsing and re-encoding
    # before checking would wrongly accept it.
    reformatted = b'{"event": "payment.succeeded", "amount": 4200}'
    assert post(api_client, hook, body=reformatted, signature=signature).status_code == 401
    # One changed byte.
    assert post(api_client, hook, body=BODY.replace(b"4200", b"4201"), signature=signature).status_code == 401
    # Trailing newline counts too.
    assert post(api_client, hook, body=BODY + b"\n", signature=signature).status_code == 401
    assert post(api_client, hook, body=BODY, signature=signature).status_code == 200


def test_binary_and_empty_bodies_can_be_signed(api_client: TestClient, relay: Relay) -> None:
    hook, secret = protected_hook(api_client, relay)

    for body in (b"", bytes(range(256))):
        assert post(api_client, hook, body=body, signature=sign(secret, body)).status_code == 200


def test_a_signature_from_another_hooks_secret_is_rejected(api_client: TestClient, relay: Relay) -> None:
    first, first_secret = protected_hook(api_client, relay)
    second, _ = protected_hook(api_client, relay)

    assert post(api_client, second, signature=sign(first_secret, BODY)).status_code == 401


def test_two_signature_headers_are_refused(api_client: TestClient, relay: Relay) -> None:
    hook, secret = protected_hook(api_client, relay)
    good, bad = sign(secret, BODY), "sha256=" + "0" * 64

    response = api_client.post(
        f"/hook/{hook['token']}", content=BODY, headers=[(HEADER, good), (HEADER, bad)]
    )

    assert response.status_code == 401


def test_a_hook_that_needs_signatures_fails_closed_when_the_key_is_gone(
    api_client: TestClient, relay: Relay, database_engine: Engine
) -> None:
    hook, secret = protected_hook(api_client, relay)

    relay.configure(relay_secret_key=Fernet.generate_key().decode())  # a different key
    wrong_key = post(api_client, hook, signature=sign(secret, BODY))
    relay.configure(relay_secret_key=None)  # no key at all
    no_key = post(api_client, hook, signature=sign(secret, BODY))

    assert wrong_key.status_code == no_key.status_code == 503
    assert capture_count(database_engine) == 0  # never accepted unchecked


def test_secrets_never_reach_the_logs_or_error_bodies(
    api_client: TestClient, relay: Relay, caplog: pytest.LogCaptureFixture
) -> None:
    hook, secret = protected_hook(api_client, relay)
    bad = sign(secret, b"another body")

    with caplog.at_level(logging.DEBUG):
        rejected = post(api_client, hook, signature=bad)
        relay.configure(relay_secret_key=None)
        unavailable = post(api_client, hook, signature=sign(secret, BODY))

    # The test client itself logs the URLs it calls (httpx); only HookLens's own
    # log lines matter here.
    ours = "\n".join(r.getMessage() for r in caplog.records if not r.name.startswith(("httpx", "httpcore")))
    everything = ours + rejected.text + unavailable.text
    assert secret not in everything and bad not in everything
    assert hook["token"] not in ours


def test_a_rejected_request_does_not_echo_the_body_or_secret(api_client: TestClient, relay: Relay) -> None:
    hook, secret = protected_hook(api_client, relay)

    response = post(api_client, hook, body=b"sensitive-payload-123", signature="sha256=" + "1" * 64)

    assert "sensitive-payload-123" not in response.text and secret not in response.text
