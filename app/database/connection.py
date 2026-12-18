from collections.abc import Generator
from functools import lru_cache

from sqlalchemy import Engine
from sqlmodel import Session, create_engine

from app.core.config import get_settings


@lru_cache
def get_engine() -> Engine:
    """Create the SQLModel engine once.

    create_engine() does not open a connection; it only prepares a pool.
    pool_pre_ping checks a connection is alive before using it; the pool limits
    and timeouts come from the DB_* settings.
    """
    settings = get_settings()
    return create_engine(
        settings.database_url,
        pool_pre_ping=True,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout,
        pool_recycle=settings.db_pool_recycle_seconds,
        # Do not hang for minutes when the database is unreachable.
        connect_args={"connect_timeout": settings.db_connect_timeout},
    )


def get_session() -> Generator[Session, None, None]:
    """FastAPI dependency: one database session per request, always closed."""
    with Session(get_engine()) as session:
        yield session
