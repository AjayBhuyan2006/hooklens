"""add relay delivery fields

Revision ID: b268ec4ee2a7
Revises: 0c918e5e902b
Create Date: 2026-12-11 15:46:55.389554

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel


# revision identifiers, used by Alembic.
revision: str = 'b268ec4ee2a7'
down_revision: Union[str, Sequence[str], None] = '0c918e5e902b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema.

    The status column is a plain VARCHAR(20), so the new "processing" value
    needs no change here (that is why the enum was created as non-native).
    """
    op.add_column('captures', sa.Column('relay_secrets', sa.Text(), nullable=True))
    # A temporary server default lets the NOT NULL column be added even if the
    # table already contains rows (none are expected: nothing created attempts
    # before this phase).
    op.add_column(
        'delivery_attempts',
        sa.Column('destination_url', sa.Text(), nullable=False, server_default=''),
    )
    op.alter_column('delivery_attempts', 'destination_url', server_default=None)
    op.add_column('delivery_attempts', sa.Column('response_preview', sa.Text(), nullable=True))
    op.add_column('delivery_attempts', sa.Column('started_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('delivery_attempts', sa.Column('duration_ms', sa.Integer(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('delivery_attempts', 'duration_ms')
    op.drop_column('delivery_attempts', 'started_at')
    op.drop_column('delivery_attempts', 'response_preview')
    op.drop_column('delivery_attempts', 'destination_url')
    op.drop_column('captures', 'relay_secrets')
