from fastapi import APIRouter

from app.routers.dependencies import API_ROUTER_DEPENDENCIES, CurrentUser, SessionDep, SettingsDep
from app.schemas.retention import RetentionRead, RetentionUpdate
from app.services import retention_settings

router = APIRouter(prefix="/api/retention", tags=["retention"], dependencies=API_ROUTER_DEPENDENCIES)


@router.get("", response_model=RetentionRead)
def get_retention(session: SessionDep, user: CurrentUser, settings: SettingsDep) -> RetentionRead:
    """How long this account's captured requests are kept."""
    return retention_settings.read(session, user, settings)


@router.put("", response_model=RetentionRead)
def set_retention(
    body: RetentionUpdate, session: SessionDep, user: CurrentUser, settings: SettingsDep
) -> RetentionRead:
    """Choose how many days your captures are kept (null = follow the server default).

    The cleanup itself runs in the worker; captures with an unfinished delivery are kept.
    """
    return retention_settings.update(session, user, body.days, settings)
