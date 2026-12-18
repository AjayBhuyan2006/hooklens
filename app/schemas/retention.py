from datetime import datetime

from pydantic import BaseModel, Field


class RetentionRead(BaseModel):
    """Retention settings of the signed-in user (nothing about other users)."""

    enabled: bool = Field(description="True when this account's captures are deleted after some age")
    effective_days: int | None = Field(description="Days captures are kept; null = forever")
    own_days: int | None = Field(description="The user's own choice; null = follow the server default")
    server_default_days: int | None = Field(description="RETENTION_DAYS of the server; null = keep forever")
    max_days: int
    last_run_at: datetime | None = Field(description="When the cleanup last ran on the server")
    last_run_status: str | None


class RetentionUpdate(BaseModel):
    """`days: null` goes back to the server default."""

    days: int | None = Field(ge=1, le=3650)
