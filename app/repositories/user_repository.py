"""Database queries for users."""

from sqlmodel import Session, select

from app.models.user import User


def get_by_id(session: Session, user_id: int) -> User | None:
    return session.get(User, user_id)


def get_by_email(session: Session, email: str) -> User | None:
    return session.exec(select(User).where(User.email == email)).first()


def get_by_google_id(session: Session, google_id: str) -> User | None:
    return session.exec(select(User).where(User.google_id == google_id)).first()


def add(session: Session, user: User) -> User:
    """Insert and commit. May raise IntegrityError (duplicate email)."""
    session.add(user)
    session.commit()
    session.refresh(user)
    return user
