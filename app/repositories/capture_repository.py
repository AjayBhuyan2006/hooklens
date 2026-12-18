"""Database queries for captures. No business rules live here.

The list queries use defer(Capture.body): a body can be up to MAX_BODY_BYTES,
and a table of 50 rows must not drag 50 bodies out of the database.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import and_, exists
from sqlalchemy.orm import aliased, defer
from sqlmodel import Session, SQLModel, func, select

from app.models.capture import Capture
from app.models.delivery_attempt import DeliveryAttempt
from app.models.delivery_job import DeliveryJob, DeliveryJobStatus
from app.models.hook import Hook


def save(
    session: Session,
    capture: Capture,
    job_factory: Callable[[int], SQLModel] | None = None,
) -> int:
    """Insert a capture, commit, and return its new id.

    `job_factory` builds a second row that needs the capture's id (a delivery
    job). It is inserted before the commit, so both rows are saved by ONE
    transaction: they succeed or fail together.

    The id is read after flush() but before commit(). After a commit the
    object is expired, and touching it would reload the whole row, including
    the request body, just to read one number.

    May raise sqlalchemy.exc.SQLAlchemyError.
    """
    session.add(capture)
    session.flush()
    capture_id = capture.id
    if job_factory is not None and capture_id is not None:
        session.add(job_factory(capture_id))
    session.commit()
    if capture_id is None:  # pragma: no cover - flush always assigns the id
        raise RuntimeError("Capture was saved without an id")
    return capture_id


def list_for_hook(
    session: Session, hook_id: int, skip: int, limit: int
) -> Sequence[Capture]:
    """One hook's captures, newest first, without their bodies."""
    statement = (
        select(Capture)
        .options(defer(Capture.body), defer(Capture.relay_secrets))
        .where(Capture.hook_id == hook_id)
        .order_by(Capture.received_at.desc(), Capture.id.desc())
        .offset(skip)
        .limit(limit)
    )
    return session.exec(statement).all()


def count_for_hook(session: Session, hook_id: int) -> int:
    statement = select(func.count()).select_from(Capture).where(Capture.hook_id == hook_id)
    return session.exec(statement).one()


def get_for_hook(session: Session, hook_id: int, capture_id: int) -> Capture | None:
    """A capture, but only if it belongs to the given hook."""
    statement = select(Capture).where(Capture.id == capture_id, Capture.hook_id == hook_id)
    return session.exec(statement).first()


def get_for_hook_locked(session: Session, hook_id: int, capture_id: int) -> Capture | None:
    """Like get_for_hook, but locks the row until the transaction ends.

    Two simultaneous replays of the same capture then take turns instead of
    both passing the "is a replay already running?" check.
    """
    statement = (
        select(Capture)
        .where(Capture.id == capture_id, Capture.hook_id == hook_id)
        .with_for_update()
    )
    return session.exec(statement).first()


def exists_for_hook(session: Session, hook_id: int, capture_id: int) -> bool:
    """True if the capture exists AND belongs to the hook (loads no body)."""
    statement = select(Capture.id).where(Capture.id == capture_id, Capture.hook_id == hook_id)
    return session.exec(statement).first() is not None


# ---- search across one user's hooks ---------------------------------------

DELIVERY_STATUSES = ("none", "pending", "retrying", "processing", "success", "failed")


@dataclass(frozen=True)
class CaptureFilters:
    """Every filter is optional; the ones given are combined with AND.

    All values must already be validated (the router does that).
    """

    hook_id: int | None = None
    methods: tuple[str, ...] = ()
    path_contains: str | None = None
    ip_address: str | None = None
    content_type: str | None = None
    event_name: str | None = None
    # Where the capture's NEWEST delivery job stands, or "none" for no job at all.
    delivery_status: str | None = None
    # The destination answered with this status code in ANY attempt of the capture.
    response_status: int | None = None
    received_from: datetime | None = None
    received_to: datetime | None = None
    newest_first: bool = True


def _like_escape(text: str) -> str:
    """Make %, _ and the escape character itself literal inside LIKE."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _newest_job_matches(condition):
    """EXISTS(the newest job of this capture AND condition).

    The inner subquery reads the end of ix_delivery_jobs_capture_id_id, so it
    costs one index probe per candidate capture.
    """
    # An alias, so the inner MAX() is not mixed up with the outer delivery_jobs row.
    inner = aliased(DeliveryJob)
    # correlate(Capture): the inner query must use the OUTER capture row, not add
    # `captures` to its own FROM list (which would make it the newest job of ALL captures).
    newest = (
        select(func.max(inner.id)).where(inner.capture_id == Capture.id).correlate(Capture).scalar_subquery()
    )
    return exists().where(DeliveryJob.capture_id == Capture.id, DeliveryJob.id == newest, condition).correlate(Capture)


def _delivery_condition(state: str):
    if state == "none":
        return ~exists().where(DeliveryJob.capture_id == Capture.id)
    if state == "pending":
        return _newest_job_matches(
            and_(DeliveryJob.status == DeliveryJobStatus.PENDING, DeliveryJob.current_attempt == 0)
        )
    if state == "retrying":
        return _newest_job_matches(
            and_(DeliveryJob.status == DeliveryJobStatus.PENDING, DeliveryJob.current_attempt > 0)
        )
    status = {
        "processing": DeliveryJobStatus.PROCESSING,
        "success": DeliveryJobStatus.COMPLETED,
        "failed": DeliveryJobStatus.FAILED,
    }[state]
    return _newest_job_matches(DeliveryJob.status == status)


def _conditions(user_id: int, f: CaptureFilters) -> list:
    """The WHERE conditions. The first one is the ownership rule: a capture is
    only ever reachable through a hook of the signed-in user."""
    conditions = [Hook.user_id == user_id]
    if f.hook_id is not None:
        conditions.append(Capture.hook_id == f.hook_id)
    if f.methods:
        conditions.append(Capture.method.in_(f.methods))
    if f.path_contains:
        conditions.append(Capture.path.ilike(f"%{_like_escape(f.path_contains)}%", escape="\\"))
    if f.ip_address:
        conditions.append(Capture.ip_address == f.ip_address)
    if f.content_type:
        conditions.append(Capture.content_type == f.content_type)
    if f.event_name:
        conditions.append(Capture.event_name == f.event_name)
    if f.received_from is not None:
        conditions.append(Capture.received_at >= f.received_from)
    if f.received_to is not None:
        conditions.append(Capture.received_at <= f.received_to)
    if f.delivery_status:
        conditions.append(_delivery_condition(f.delivery_status))
    if f.response_status is not None:
        conditions.append(
            exists().where(
                DeliveryAttempt.capture_id == Capture.id,
                DeliveryAttempt.response_status_code == f.response_status,
            )
        )
    return conditions


def search_for_user(
    session: Session, user_id: int, filters: CaptureFilters, skip: int, limit: int
) -> list[tuple[Capture, str | None]]:
    """A page of the user's captures that match, with each hook's name, without bodies.

    Sorted by received_at (the id breaks ties so pages never overlap or skip).
    """
    order = (
        (Capture.received_at.desc(), Capture.id.desc())
        if filters.newest_first
        else (Capture.received_at.asc(), Capture.id.asc())
    )
    statement = (
        select(Capture, Hook.name)
        .options(defer(Capture.body), defer(Capture.relay_secrets))
        .join(Hook, Hook.id == Capture.hook_id)
        .where(*_conditions(user_id, filters))
        .order_by(*order)
        .offset(skip)
        .limit(limit)
    )
    return [(capture, hook_name) for capture, hook_name in session.exec(statement).all()]


def count_for_user_matching(session: Session, user_id: int, filters: CaptureFilters) -> int:
    statement = (
        select(func.count())
        .select_from(Capture)
        .join(Hook, Hook.id == Capture.hook_id)
        .where(*_conditions(user_id, filters))
    )
    return session.exec(statement).one()


def count_for_user(session: Session, user_id: int) -> int:
    return count_for_user_matching(session, user_id, CaptureFilters())
