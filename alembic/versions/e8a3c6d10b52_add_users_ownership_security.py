"""add users, hook ownership, signing secrets and rate limit counters (Phase 8)

Existing hooks (created before accounts existed) get user_id = NULL. That is
deliberate: guessing an owner would hand somebody else's data to whoever
registers first. They keep capturing webhooks and relaying, but no account can
see them until their owner claims them with

    python -m app.claim_legacy_hooks --email you@example.com

Revision ID: e8a3c6d10b52
Revises: d7e2b5a91c34
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e8a3c6d10b52"
down_revision: str | None = "d7e2b5a91c34"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    op.add_column("hooks", sa.Column("user_id", sa.Integer(), nullable=True))
    op.add_column("hooks", sa.Column("signing_secret_encrypted", sa.String(), nullable=True))
    op.add_column(
        "hooks",
        sa.Column("signature_required", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("ix_hooks_user_id", "hooks", ["user_id"])
    op.create_foreign_key(
        "fk_hooks_user_id_users", "hooks", "users", ["user_id"], ["id"], ondelete="CASCADE"
    )

    op.create_table(
        "rate_limit_counters",
        sa.Column("key", sa.String(length=200), primary_key=True),
        sa.Column("window_start", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("count", sa.Integer(), nullable=False),
    )
    op.create_index("ix_rate_limit_counters_window_start", "rate_limit_counters", ["window_start"])


def downgrade() -> None:
    op.drop_index("ix_rate_limit_counters_window_start", table_name="rate_limit_counters")
    op.drop_table("rate_limit_counters")
    op.drop_constraint("fk_hooks_user_id_users", "hooks", type_="foreignkey")
    op.drop_index("ix_hooks_user_id", table_name="hooks")
    op.drop_column("hooks", "signature_required")
    op.drop_column("hooks", "signing_secret_encrypted")
    op.drop_column("hooks", "user_id")
    op.drop_index("ix_users_email", table_name="users")
    op.drop_table("users")
