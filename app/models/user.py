from datetime import datetime

from sqlalchemy import Column, DateTime
from sqlmodel import Field, SQLModel

from app.core.time import utc_now


class User(SQLModel, table=True):
    """A person who can sign in. Hooks belong to a user (hooks.user_id).

    Only a password HASH is stored (Argon2, see core/security.py), never the
    password. Emails are stored lower-case, so "A@x.com" and "a@x.com" are the
    same account; the unique constraint then makes that a database guarantee.
    """

    __tablename__ = "users"

    id: int | None = Field(default=None, primary_key=True)
    email: str = Field(max_length=254, unique=True, index=True)
    # NULL for people who only ever sign in with Google.
    password_hash: str | None = Field(default=None, max_length=255)
    is_active: bool = Field(default=True)
    # How the account was created: "password" or "google". An account can later
    # gain the other method too (see google_id / password_hash).
    auth_provider: str = Field(default="password", max_length=20)
    # Google's stable account id (the "sub" claim). Unique, so one Google
    # account can never belong to two users. NULL if Google was never used.
    google_id: str | None = Field(default=None, max_length=64, unique=True)
    # True once ownership of the email address is proven (verification link or
    # Google). Accounts that existed before this feature were marked true by the
    # migration with email_verified_at left empty ("trusted, never proven").
    email_verified: bool = Field(default=False)
    email_verified_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    full_name: str | None = Field(default=None, max_length=200)
    # How many days this person's captures are kept. NULL = use the server's
    # default (RETENTION_DAYS; 0 there means "keep forever"). See retention_service.
    retention_days: int | None = Field(default=None, ge=1, le=3650)
    created_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
