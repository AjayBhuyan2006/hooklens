"""Finding the event name of a captured webhook, when that can be done reliably.

HookLens does not guess. A name is returned only from:

1. a header that a well-known sender uses for exactly this purpose
   (GitHub, GitLab, Bitbucket, Gitea, Shopify, WooCommerce, and the generic
   X-Event-Type / X-Webhook-Event / X-Event-Name), or
2. a top-level string field of a JSON object body: event_type, eventType,
   event_name, event or type (Stripe, Svix, many others use "type").

Anything else gives None, and the request simply has no event name. The name
must be a short string of printable characters. Nested fields (Slack puts the
event under "event.type") and "action" fields are not used: they are not
reliably an event name.
"""

import json

# Checked in this order. Header names are lower-case, as stored.
EVENT_HEADERS = (
    "x-github-event",
    "x-gitlab-event",
    "x-gitea-event",
    "x-gogs-event",
    "x-event-key",  # Bitbucket
    "x-shopify-topic",
    "x-wc-webhook-event",  # WooCommerce
    "x-wc-webhook-topic",
    "x-event-type",
    "x-webhook-event",
    "x-event-name",
)
# Checked in this order.
EVENT_BODY_FIELDS = ("event_type", "eventType", "event_name", "event", "type")

MAX_EVENT_LENGTH = 100
# Parsing a huge body just to look for one key is not worth it.
MAX_BODY_BYTES_TO_PARSE = 256 * 1024


def clean_name(value: object) -> str | None:
    """A usable event name, or None."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or len(value) > MAX_EVENT_LENGTH or not value.isprintable():
        return None
    return value


def normalize_content_type(value: str | None) -> str | None:
    """"Application/JSON; charset=utf-8" -> "application/json"."""
    if not value:
        return None
    media_type = value.split(";", 1)[0].strip().lower()
    return media_type[:255] or None


def extract_event_name(headers: dict[str, str], content_type: str | None, body: bytes) -> str | None:
    for name in EVENT_HEADERS:
        found = clean_name(headers.get(name))
        if found:
            return found
    if content_type and "json" in content_type and 0 < len(body) <= MAX_BODY_BYTES_TO_PARSE:
        try:
            data = json.loads(body)
        except (ValueError, RecursionError):
            return None
        if isinstance(data, dict):
            for field in EVENT_BODY_FIELDS:
                found = clean_name(data.get(field))
                if found:
                    return found
    return None
