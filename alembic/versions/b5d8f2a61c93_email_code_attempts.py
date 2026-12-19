"""email verification by 4-digit code: count wrong guesses

* email_verification_tokens.attempts: how many guesses were made against this
  code. After EMAIL_CODE_MAX_ATTEMPTS the code is thrown away.
* Unused rows are deleted: they hold old emailed LINKS (64-character hashes) that
  can no longer be used, since verification now needs the emailed CODE. People who
  registered but never confirmed simply ask for a new code. Used rows (history)
  and every user stay untouched.

Revision ID: b5d8f2a61c93
Revises: a9c3e5b71d24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b5d8f2a61c93"
down_revision: str | None = "a9c3e5b71d24"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "email_verification_tokens",
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.execute("DELETE FROM email_verification_tokens WHERE used_at IS NULL")


def downgrade() -> None:
    op.drop_column("email_verification_tokens", "attempts")
