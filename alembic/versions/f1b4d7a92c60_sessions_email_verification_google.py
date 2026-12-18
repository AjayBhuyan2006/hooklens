"""server-side sessions, email verification and Google sign-in

* users.password_hash becomes nullable (people who only use Google have none).
* users gets google_id (unique), auth_provider, email_verified,
  email_verified_at and full_name.
* EXISTING users are kept exactly as they are, passwords included, and are
  marked email_verified = true with email_verified_at left empty. Their
  addresses were never proven, but locking everybody out of a running system
  until they click a link would be worse; the empty timestamp records that
  they were trusted rather than verified. New accounts start unverified.
* auth_sessions: one row per signed-in browser (token stored as a hash).
* email_verification_tokens: single-use verification links (stored as hashes).

Logins issued before this migration (signed tokens in a cookie) stop working,
so everybody signs in once more.

Revision ID: f1b4d7a92c60
Revises: e8a3c6d10b52
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f1b4d7a92c60"
down_revision: str | None = "e8a3c6d10b52"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("users", "password_hash", existing_type=sa.String(length=255), nullable=True)
    op.add_column("users", sa.Column("auth_provider", sa.String(length=20), nullable=False, server_default="password"))
    op.add_column("users", sa.Column("google_id", sa.String(length=64), nullable=True))
    op.add_column("users", sa.Column("email_verified", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("users", sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("full_name", sa.String(length=200), nullable=True))
    # Rows that exist now were just filled with true above. From now on new
    # rows must prove their email, so the default flips to false.
    op.alter_column("users", "email_verified", server_default=sa.false())
    op.alter_column("users", "auth_provider", server_default=None)
    op.create_unique_constraint("uq_users_google_id", "users", ["google_id"])

    op.create_table(
        "auth_sessions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("absolute_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
    )
    op.create_index("ix_auth_sessions_user_id", "auth_sessions", ["user_id"])
    op.create_index("ix_auth_sessions_token_hash", "auth_sessions", ["token_hash"], unique=True)
    op.create_index("ix_auth_sessions_expires_at", "auth_sessions", ["expires_at"])

    op.create_table(
        "email_verification_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_email_verification_tokens_user_id", "email_verification_tokens", ["user_id"])
    op.create_index(
        "ix_email_verification_tokens_token_hash", "email_verification_tokens", ["token_hash"], unique=True
    )


def downgrade() -> None:
    op.drop_table("email_verification_tokens")
    op.drop_table("auth_sessions")
    op.drop_constraint("uq_users_google_id", "users", type_="unique")
    for column in ("full_name", "email_verified_at", "email_verified", "google_id", "auth_provider"):
        op.drop_column("users", column)
    # Google-only users have no password; they cannot exist in the old schema.
    op.execute("DELETE FROM users WHERE password_hash IS NULL")
    op.alter_column("users", "password_hash", existing_type=sa.String(length=255), nullable=False)
