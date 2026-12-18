"""Database queries for hooks. No business rules live here."""

from collections.abc import Sequence

from sqlmodel import Session, func, select

from app.models.capture import Capture
from app.models.hook import Hook


def get_by_id(session: Session, hook_id: int) -> Hook | None:
    return session.get(Hook, hook_id)


def get_for_user(session: Session, hook_id: int, user_id: int) -> Hook | None:
    """A hook, but only if this user owns it."""
    statement = select(Hook).where(Hook.id == hook_id, Hook.user_id == user_id)
    return session.exec(statement).first()


def get_by_token(session: Session, token: str) -> Hook | None:
    """Look a hook up by its secret token (the column has a unique index)."""
    statement = select(Hook).where(Hook.token == token)
    return session.exec(statement).first()


def _user_conditions(user_id: int, name_contains: str | None, active: bool | None) -> list:
    conditions = [Hook.user_id == user_id]
    if name_contains:
        escaped = name_contains.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        conditions.append(Hook.name.ilike(f"%{escaped}%", escape="\\"))
    if active is not None:
        conditions.append(Hook.is_active == active)
    return conditions


def list_for_user(
    session: Session,
    user_id: int,
    skip: int,
    limit: int,
    *,
    name_contains: str | None = None,
    active: bool | None = None,
    newest_first: bool = True,
) -> Sequence[Hook]:
    """One user's hooks, filtered and sorted by creation. The id tie-breaker keeps pagination stable."""
    order = (Hook.created_at.desc(), Hook.id.desc()) if newest_first else (Hook.created_at.asc(), Hook.id.asc())
    statement = (
        select(Hook)
        .where(*_user_conditions(user_id, name_contains, active))
        .order_by(*order)
        .offset(skip)
        .limit(limit)
    )
    return session.exec(statement).all()


def count_for_user(
    session: Session, user_id: int, *, name_contains: str | None = None, active: bool | None = None
) -> int:
    statement = (
        select(func.count()).select_from(Hook).where(*_user_conditions(user_id, name_contains, active))
    )
    return session.exec(statement).one()


def capture_stats(session: Session, hook_ids: Sequence[int]) -> dict[int, tuple[int, object]]:
    """{hook_id: (number of captures, time of the newest)} for the given hooks.

    ONE grouped query for a whole page of hooks (no query per hook). Hooks
    without captures are absent.
    """
    if not hook_ids:
        return {}
    statement = (
        select(Capture.hook_id, func.count(), func.max(Capture.received_at))
        .where(Capture.hook_id.in_(hook_ids))
        .group_by(Capture.hook_id)
    )
    return {hook_id: (count, last) for hook_id, count, last in session.exec(statement).all()}


def save(session: Session, hook: Hook) -> Hook:
    """Insert or update a hook and commit.

    May raise sqlalchemy.exc.IntegrityError (for example on a duplicate token).
    """
    session.add(hook)
    session.commit()
    session.refresh(hook)
    return hook


def delete(session: Session, hook: Hook) -> None:
    """Delete a hook. Its captures and delivery attempts are deleted with it,
    both by the ORM cascade and by the database's ON DELETE CASCADE."""
    session.delete(hook)
    session.commit()
