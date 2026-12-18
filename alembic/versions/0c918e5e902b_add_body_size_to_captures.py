"""add body_size to captures

Revision ID: 0c918e5e902b
Revises: 5a2d6ed204ae
Create Date: 2026-12-10 12:05:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel


# revision identifiers, used by Alembic.
revision: str = '0c918e5e902b'
down_revision: Union[str, Sequence[str], None] = '5a2d6ed204ae'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # A temporary server default lets the NOT NULL column be added even if
    # the table already contains rows.
    op.add_column(
        'captures',
        sa.Column('body_size', sa.Integer(), nullable=False, server_default='0'),
    )
    # Fill in the real size for any rows that already exist.
    op.execute("UPDATE captures SET body_size = octet_length(body)")
    # From now on the application always supplies the value.
    op.alter_column('captures', 'body_size', server_default=None)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('captures', 'body_size')
