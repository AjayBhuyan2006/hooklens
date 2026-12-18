"""Business logic for hook management."""

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from app.core.secret_box import SecretBox
from app.models.hook import Hook, generate_token
from app.repositories import hook_repository
from app.schemas.hook import HookCreate, HookRead, HookUpdate
from app.services import signature_service

MAX_TOKEN_ATTEMPTS = 5


class HookNotFoundError(Exception):
    """Raised when a hook id does not exist."""


class HookInactiveError(Exception):
    """Raised when a webhook arrives for a hook that is switched off."""


class SigningSecretRequiredError(Exception):
    """Signature checking was requested for a hook that has no signing secret."""


class TokenGenerationError(Exception):
    """Raised if a unique token could not be generated (practically never)."""


def build_webhook_url(public_base_url: str, token: str) -> str:
    """Build the public URL a third-party service will send webhooks to.

    The matching route is /hook/{token} (see routers/webhook.py).
    """
    return f"{public_base_url.rstrip('/')}/hook/{token}"


def relay_status(hook: Hook) -> str:
    if not hook.relay_url:
        return "not_configured"
    return "active" if hook.is_active else "paused"


def to_read_schema(
    hook: Hook, public_base_url: str, stats: tuple[int, datetime | None] | None = None
) -> HookRead:
    count, last_capture_at = stats or (0, None)
    return HookRead(
        capture_count=count,
        last_capture_at=last_capture_at,
        relay_status=relay_status(hook),
        id=hook.id,
        name=hook.name,
        token=hook.token,
        webhook_url=build_webhook_url(public_base_url, hook.token),
        relay_url=hook.relay_url,
        is_active=hook.is_active,
        has_signing_secret=hook.signing_secret_encrypted is not None,
        signature_required=hook.signature_required,
        created_at=hook.created_at,
    )


def create_hook(session: Session, data: HookCreate, user_id: int) -> Hook:
    """Create a hook with a fresh secure token.

    Uniqueness is guaranteed by the database's unique constraint. If two
    tokens ever collided, the insert fails and we retry with a new token.
    """
    for _ in range(MAX_TOKEN_ATTEMPTS):
        hook = Hook(
            token=generate_token(),
            name=data.name,
            relay_url=data.relay_url,
            user_id=user_id,
        )
        try:
            return hook_repository.save(session, hook)
        except IntegrityError:
            session.rollback()
    raise TokenGenerationError("Could not generate a unique token")


def list_hooks(
    session: Session,
    user_id: int,
    skip: int,
    limit: int,
    *,
    name_contains: str | None = None,
    active: bool | None = None,
    newest_first: bool = True,
) -> Sequence[Hook]:
    return hook_repository.list_for_user(
        session,
        user_id,
        skip=skip,
        limit=limit,
        name_contains=name_contains,
        active=active,
        newest_first=newest_first,
    )


def count_hooks(
    session: Session, user_id: int, *, name_contains: str | None = None, active: bool | None = None
) -> int:
    return hook_repository.count_for_user(session, user_id, name_contains=name_contains, active=active)


def read_schemas(session: Session, hooks: Sequence[Hook], public_base_url: str) -> list[HookRead]:
    """HookRead objects for several hooks with their capture statistics, using
    ONE grouped query for all of them (not one per hook)."""
    stats = hook_repository.capture_stats(session, [hook.id for hook in hooks])
    return [to_read_schema(hook, public_base_url, stats.get(hook.id)) for hook in hooks]


def read_schema(session: Session, hook: Hook, public_base_url: str) -> HookRead:
    return read_schemas(session, [hook], public_base_url)[0]


def get_active_hook_by_token(session: Session, token: str) -> Hook:
    """Find the hook a webhook request is addressed to.

    Unknown tokens and deleted hooks look the same (HookNotFoundError); a hook
    that exists but is switched off raises HookInactiveError.
    """
    hook = hook_repository.get_by_token(session, token)
    if hook is None:
        raise HookNotFoundError(token)
    if not hook.is_active:
        raise HookInactiveError(hook.id)
    return hook


def update_hook(session: Session, hook: Hook, data: HookUpdate) -> Hook:
    """Apply only the fields the client sent. The token can never change.

    `hook` was already checked to belong to the signed-in user.
    """
    changes = data.model_dump(exclude_unset=True)
    if changes.get("signature_required") and hook.signing_secret_encrypted is None:
        raise SigningSecretRequiredError(hook.id)
    for field_name, value in changes.items():
        setattr(hook, field_name, value)
    return hook_repository.save(session, hook)


def set_signing_secret(
    session: Session, hook: Hook, secret_box: SecretBox, supplied: str | None
) -> tuple[Hook, str | None]:
    """Store a new signing secret (encrypted). Returns (hook, generated secret
    or None when the caller supplied their own)."""
    secret = supplied or signature_service.generate_secret()
    hook.signing_secret_encrypted = secret_box.encrypt({"secret": secret})
    hook = hook_repository.save(session, hook)
    return hook, None if supplied else secret


def remove_signing_secret(session: Session, hook: Hook) -> Hook:
    hook.signing_secret_encrypted = None
    hook.signature_required = False
    return hook_repository.save(session, hook)


def delete_hook(session: Session, hook: Hook) -> None:
    hook_repository.delete(session, hook)
