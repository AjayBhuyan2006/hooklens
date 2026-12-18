from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Query

from app.routers.dependencies import API_ROUTER_DEPENDENCIES, CurrentUser, SessionDep
from app.schemas.analytics import AnalyticsOverview
from app.services import analytics_service

router = APIRouter(prefix="/api/analytics", tags=["analytics"], dependencies=API_ROUTER_DEPENDENCIES)


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


@router.get("/overview", response_model=AnalyticsOverview)
def overview(
    session: SessionDep,
    user: CurrentUser,
    start: Annotated[datetime | None, Query(description="ISO 8601; no zone = UTC. Default: 7 days before `end`")] = None,
    end: Annotated[datetime | None, Query(description="ISO 8601; default: now")] = None,
    hook_id: Annotated[int | None, Query(ge=1, le=2_147_483_647)] = None,
    timezone: Annotated[str, Query(max_length=64, pattern=r"^[A-Za-z0-9_+\-/]+$", description="IANA name, e.g. Asia/Kolkata")] = "UTC",
) -> AnalyticsOverview:
    """Statistics for the signed-in user's hooks inside a date range.

    Every number is computed by PostgreSQL (COUNT / GROUP BY); nothing is loaded
    into memory. A range of up to 48 hours is grouped by hour, longer ones by day,
    up to 366 days. `hook_id` narrows everything to one of your hooks.
    """
    return analytics_service.overview(
        session,
        user_id=user.id,
        start=_aware(start),
        end=_aware(end),
        hook_id=hook_id,
        timezone_name=timezone,
    )
