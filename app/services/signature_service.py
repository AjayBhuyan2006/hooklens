"""HMAC-SHA256 signatures for incoming webhooks.

HookLens signature format
-------------------------
The sender computes

    signature = HMAC-SHA256(key = signing secret, message = the raw request body)

and sends it in one header, as lower-case hexadecimal with a fixed prefix:

    X-HookLens-Signature: sha256=<64 hex characters>

"Raw request body" means the exact bytes sent over the wire, not a parsed and
re-serialised JSON document. HookLens computes the same HMAC over the same
bytes and compares the two values in constant time (hmac.compare_digest), so
the comparison does not leak, through timing, how many leading characters were
right.

This is HookLens's OWN format. It is not the format used by Stripe, GitHub or
any other provider (they sign different strings and use different headers), and
no automatic compatibility with them is claimed.

What it does not do: the signature covers the body only. It does not include a
timestamp, so a captured signed request could be sent again by someone who
obtains it (they would still need the hook's secret URL token).
"""

import hmac
import secrets
from hashlib import sha256

SIGNATURE_HEADER = "x-hooklens-signature"
PREFIX = "sha256="
HEX_LENGTH = 64

CODE_MISSING = "signature_missing"
CODE_MALFORMED = "signature_malformed"
CODE_INVALID = "signature_invalid"

MESSAGES = {
    CODE_MISSING: "The X-HookLens-Signature header is missing.",
    CODE_MALFORMED: "The X-HookLens-Signature header must look like sha256=<64 hex characters>.",
    CODE_INVALID: "The signature does not match the request body.",
}


class SignatureError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code
        self.message = MESSAGES[code]


def generate_secret() -> str:
    """A new random signing secret (256 bits from the operating system)."""
    return "whsec_" + secrets.token_urlsafe(32)


def compute_signature(secret: str, body: bytes) -> str:
    """The header value for a body, e.g. for a sender or for tests."""
    return PREFIX + hmac.new(secret.encode(), body, sha256).hexdigest()


def verify(secret: str, body: bytes, header_values: list[str]) -> None:
    """Return normally if the signature is right, else raise SignatureError."""
    if not header_values or not "".join(header_values).strip():
        raise SignatureError(CODE_MISSING)
    if len(header_values) != 1:
        raise SignatureError(CODE_MALFORMED)
    value = header_values[0].strip()
    if not value.startswith(PREFIX):
        raise SignatureError(CODE_MALFORMED)
    given_hex = value[len(PREFIX) :]
    if len(given_hex) != HEX_LENGTH:
        raise SignatureError(CODE_MALFORMED)
    try:
        given = bytes.fromhex(given_hex)
    except ValueError:
        raise SignatureError(CODE_MALFORMED) from None
    expected = hmac.new(secret.encode(), body, sha256).digest()
    if not hmac.compare_digest(given, expected):
        raise SignatureError(CODE_INVALID)
