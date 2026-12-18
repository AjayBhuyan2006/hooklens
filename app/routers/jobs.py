from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query, Response, status

from app.core.http import TOTAL_COUNT_HEADER
from app.routers.dependencies import API_ROUTER_DEPENDENCIES, CurrentUser, SessionDep, SettingsDep
from app.schemas.delivery import DeliveryCounts, DeliveryJobRead, DeliveryJobSummary, RetryRequest
from app.services import job_service, rate_limiter

router = APIRouter(prefix="/api/jobs", tags=["deliveries"], dependencies=API_ROUTER_DEPENDENCIES)

JobState = Literal["pending", "retrying", "processing", "completed", "failed"]


@router.get("", response_model=list[DeliveryJobSummary])
def list_jobs(
    response: Response,
    session: SessionDep,
    user: CurrentUser,
    state: JobState | None = None,
    hook_id: Annotated[int | None, Query(ge=1, le=2_147_483_647)] = None,
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[DeliveryJobSummary]:
    """Delivery jobs across the signed-in user's hooks, newest first.

    `state`: pending (not tried yet), retrying (a retry is scheduled),
    processing, completed, failed (gave up). The total number of matches is in
    the X-Total-Count header.
    """
    jobs, total = job_service.list_overview(
        session, user_id=user.id, state=state, hook_id=hook_id, skip=skip, limit=limit
    )
    response.headers[TOTAL_COUNT_HEADER] = str(total)
    return jobs


@router.get("/summary", response_model=DeliveryCounts)
def job_counts(
    session: SessionDep,
    user: CurrentUser,
    hook_id: Annotated[int | None, Query(ge=1, le=2_147_483_647)] = None,
) -> DeliveryCounts:
    """How many jobs are in each state."""
    return job_service.counts(session, user_id=user.id, hook_id=hook_id)


@router.post(
    "/{job_id}/retry",
    response_model=DeliveryJobRead,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        404: {"description": "No such delivery (or it belongs to somebody else)"},
        409: {"description": "Not permanently failed, already superseded by a newer delivery, or the hook cannot relay"},
    },
)
def retry_job(
    job_id: Annotated[int, Path(ge=1, le=2_147_483_647)],
    payload: RetryRequest,
    session: SessionDep,
    settings: SettingsDep,
    user: CurrentUser,
) -> DeliveryJobRead:
    """Retry a permanently failed delivery by queueing a NEW delivery job.

    The failed job and its attempts are kept untouched. The body must be
    `{"confirm": true}`. Returns 202 with the new pending job; the worker sends it.
    The destination may process the event twice if the earlier tries partly worked.
    """
    rate_limiter.enforce(session, settings, "replay", str(user.id))
    return job_service.retry_failed_job(session, user_id=user.id, job_id=job_id, settings=settings)
