from typing import Annotated, Literal

from fastapi import APIRouter, Body, HTTPException, Query, Response, status
from fastapi.exceptions import RequestValidationError

from app.core.config import Settings
from app.core.http import TOTAL_COUNT_HEADER
from app.routers.dependencies import (
    API_ROUTER_DEPENDENCIES,
    CurrentUser,
    OwnedHook,
    SecretBoxDep,
    SessionDep,
    SettingsDep,
)
from app.schemas.hook import (
    HookCreate,
    HookRead,
    HookUpdate,
    SigningSecretRead,
    SigningSecretRequest,
)
from app.services import hook_service, rate_limiter, relay_security

router = APIRouter(prefix="/api/hooks", tags=["hooks"], dependencies=API_ROUTER_DEPENDENCIES)


def check_relay_destination(relay_url: str | None, settings: Settings) -> None:
    """Refuse relay URLs that point at localhost or a private network.

    Reported like any other validation error (HTTP 422, field "relay_url"), so
    the dashboard shows it next to the field. This early check only looks at
    the address as written. The authoritative check happens when a delivery
    connects (see services/safe_transport.py).
    """
    if relay_url is None:
        return
    try:
        relay_security.check_destination_shape(
            relay_url, allow_private=settings.relay_allow_private_destinations
        )
    except relay_security.DestinationNotAllowedError as exc:
        raise RequestValidationError(
            [{"type": "value_error", "loc": ("body", "relay_url"), "msg": str(exc), "input": relay_url}]
        ) from exc


def sensitive_limit(session: SessionDep, settings: Settings, user_id: int) -> None:
    rate_limiter.enforce(session, settings, "sensitive", str(user_id))


@router.post("", response_model=HookRead, status_code=status.HTTP_201_CREATED)
def create_hook(
    payload: HookCreate,
    session: SessionDep,
    settings: SettingsDep,
    user: CurrentUser,
) -> HookRead:
    sensitive_limit(session, settings, user.id)
    check_relay_destination(payload.relay_url, settings)
    hook = hook_service.create_hook(session, payload, user.id)
    return hook_service.to_read_schema(hook, settings.public_base_url)


@router.get("", response_model=list[HookRead])
def list_hooks(
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    user: CurrentUser,
    q: Annotated[str | None, Query(min_length=1, max_length=100, description="Name contains (any case)")] = None,
    active: Annotated[bool | None, Query(description="true = active only, false = inactive only")] = None,
    sort: Literal["created_desc", "created_asc"] = "created_desc",
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[HookRead]:
    """The signed-in user's hooks. Each one carries its capture count, the time of
    its newest capture and its relay status, computed with one grouped query for
    the whole page. The total number of matches is in X-Total-Count."""
    name = q.strip() if q else None
    hooks = hook_service.list_hooks(
        session, user.id, skip=skip, limit=limit, name_contains=name, active=active,
        newest_first=sort == "created_desc",
    )
    response.headers[TOTAL_COUNT_HEADER] = str(
        hook_service.count_hooks(session, user.id, name_contains=name, active=active)
    )
    return hook_service.read_schemas(session, hooks, settings.public_base_url)


@router.get("/{hook_id}", response_model=HookRead)
def get_hook(hook: OwnedHook, session: SessionDep, settings: SettingsDep) -> HookRead:
    return hook_service.read_schema(session, hook, settings.public_base_url)


@router.patch("/{hook_id}", response_model=HookRead)
def update_hook(
    hook: OwnedHook,
    payload: HookUpdate,
    session: SessionDep,
    settings: SettingsDep,
    user: CurrentUser,
) -> HookRead:
    sensitive_limit(session, settings, user.id)
    if "relay_url" in payload.model_fields_set:
        check_relay_destination(payload.relay_url, settings)
    hook = hook_service.update_hook(session, hook, payload)
    return hook_service.read_schema(session, hook, settings.public_base_url)


@router.delete("/{hook_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_hook(
    hook: OwnedHook, session: SessionDep, settings: SettingsDep, user: CurrentUser
) -> Response:
    sensitive_limit(session, settings, user.id)
    hook_service.delete_hook(session, hook)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put(
    "/{hook_id}/signing-secret",
    response_model=SigningSecretRead,
    responses={409: {"description": "No encryption key is configured on the server"}},
)
def set_signing_secret(
    hook: OwnedHook,
    session: SessionDep,
    settings: SettingsDep,
    secret_box: SecretBoxDep,
    user: CurrentUser,
    payload: Annotated[SigningSecretRequest | None, Body()] = None,
) -> SigningSecretRead:
    """Create or ROTATE the hook's HMAC signing secret.

    Without a body HookLens generates a strong secret and returns it once in
    `signing_secret`: copy it now, it cannot be shown again. You may instead
    send your own `{"secret": "..."}` (then `signing_secret` is null).

    Rotation replaces the old secret immediately: senders still using the old
    one start failing verification (if verification is on) until they switch.
    """
    sensitive_limit(session, settings, user.id)
    if secret_box is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail="Signing secrets are stored encrypted, so the server needs RELAY_SECRET_KEY.",
        )
    supplied = payload.secret if payload else None
    hook, generated = hook_service.set_signing_secret(session, hook, secret_box, supplied)
    return SigningSecretRead(
        signing_secret=generated, hook=hook_service.read_schema(session, hook, settings.public_base_url)
    )


@router.delete("/{hook_id}/signing-secret", response_model=HookRead)
def remove_signing_secret(
    hook: OwnedHook, session: SessionDep, settings: SettingsDep, user: CurrentUser
) -> HookRead:
    """Remove the secret. Signature verification is switched off with it."""
    sensitive_limit(session, settings, user.id)
    hook = hook_service.remove_signing_secret(session, hook)
    return hook_service.read_schema(session, hook, settings.public_base_url)
