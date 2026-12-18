from sqlalchemy import select
from sqlmodel import Session

from app.core.config import Settings
from app.core.problem import ApiProblem
from app.models.retention_run import RetentionRun
from app.models.user import User
from app.schemas.retention import RetentionRead
from app.services.retention_service import user_policy


def read(session: Session, user: User, settings: Settings) -> RetentionRead:
    # Only the time/status of the last server-wide run is shown, never its counts,
    # because those include other users' data.
    last = session.execute(select(RetentionRun).order_by(RetentionRun.started_at.desc()).limit(1)).scalar_one_or_none()
    effective = user_policy(user, settings)
    return RetentionRead(
        enabled=effective is not None,
        effective_days=effective,
        own_days=user.retention_days,
        server_default_days=settings.retention_days or None,
        max_days=settings.retention_max_days,
        last_run_at=last.started_at if last else None,
        last_run_status=last.status if last else None,
    )


def update(session: Session, user: User, days: int | None, settings: Settings) -> RetentionRead:
    if days is not None and days > settings.retention_max_days:
        raise ApiProblem(422, f"Retention can be at most {settings.retention_max_days} days.", "retention_too_long")
    user.retention_days = days
    session.add(user)
    session.commit()
    session.refresh(user)
    return read(session, user, settings)
