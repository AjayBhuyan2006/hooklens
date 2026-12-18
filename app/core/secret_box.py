"""Encrypts the few secrets HookLens must keep so a relay can use them.

Why this exists: Phase 3 deliberately stores sensitive request headers (for
example Authorization) as "[REDACTED]", so the inspector can never leak them.
But a relay must send the ORIGINAL value to the destination, or the destination
would reject the request. The compromise:

* the redacted copy stays in `captures.headers` (what every API returns);
* the real values are stored separately, encrypted, in `captures.relay_secrets`;
* no schema, API response or log line ever contains that column;
* without RELAY_SECRET_KEY nothing secret is stored, and sensitive headers are
  simply not forwarded (the safe default).

Fernet = AES-128-CBC + HMAC-SHA256 from the `cryptography` package. The key
lives in the environment, never in the database, so a leaked database dump
alone does not reveal the secrets.
"""

import json

from cryptography.fernet import Fernet, InvalidToken


class SecretBoxError(Exception):
    """The stored secrets could not be decrypted (wrong or rotated key)."""


class SecretBox:
    def __init__(self, key: str) -> None:
        self._fernet = Fernet(key.encode())

    @classmethod
    def from_key(cls, key: str | None) -> "SecretBox | None":
        """Return a box, or None when no key is configured."""
        return cls(key) if key else None

    def encrypt(self, values: dict[str, str]) -> str:
        return self._fernet.encrypt(json.dumps(values).encode("utf-8")).decode("ascii")

    def decrypt(self, token: str) -> dict[str, str]:
        try:
            data = json.loads(self._fernet.decrypt(token.encode("ascii")))
        except (InvalidToken, ValueError) as exc:
            raise SecretBoxError("Stored secrets cannot be decrypted") from exc
        return {str(name): str(value) for name, value in data.items()}
