"""add delivery kind

Revision ID: c41f7a9d2e80
Revises: b268ec4ee2a7
Create Date: 2026-12-12 16:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c41f7a9d2e80'
down_revision: Union[str, Sequence[str], None] = 'b268ec4ee2a7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema.

    Every attempt that exists before this migration was an automatic delivery,
    so the temporary server default marks them all "initial". The default is
    then removed: the application always sets the value itself.
    """
    op.add_column(
        'delivery_attempts',
        sa.Column('kind', sa.VARCHAR(length=20), nullable=False, server_default='initial'),
    )
    op.alter_column('delivery_attempts', 'kind', server_default=None)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('delivery_attempts', 'kind')
