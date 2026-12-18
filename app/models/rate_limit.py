from datetime import datetime

from sqlalchemy import Column, DateTime, Index
from sqlmodel import Field, SQLModel


class RateLimitCounter(SQLModel, table=True):
    """How many times one key was used in one fixed time window.

    The key says WHAT is limited and for WHOM, for example "login:ip:203.0.113.7".
    Rows live in PostgreSQL so that every API process (and every server behind a
    load balancer) shares the same counters. Old windows are deleted
    opportunistically (see services/rate_limiter.py).
    """

    __tablename__ = "rate_limit_counters"
    __table_args__ = (Index("ix_rate_limit_counters_window_start", "window_start"),)

    key: str = Field(max_length=200, primary_key=True)
    window_start: datetime = Field(
        sa_column=Column(DateTime(timezone=True), primary_key=True, nullable=False)
    )
    count: int = Field(default=0)
