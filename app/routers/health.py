from fastapi import APIRouter, Response, status

from app.core import readiness
from app.database.connection import get_engine

router = APIRouter(tags=["health"])


@router.get("/health")
def health_check() -> dict[str, str]:
    """Liveness: the process is running. Does not touch the database."""
    return {"status": "ok"}


@router.get("/ready")
def readiness_check(response: Response) -> dict[str, str]:
    """Readiness: the database answers and the schema is at the newest migration.

    503 until both are true, so a load balancer or Docker does not send traffic
    to an instance that cannot serve it. No error details are returned.
    """
    result = readiness.check(get_engine())
    ready = result["database"] == "ok" and result["schema"] == "ok"
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ready" if ready else "not_ready", **result}
