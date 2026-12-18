"""add delivery jobs (persistent worker queue)

Revision ID: d7e2b5a91c34
Revises: c41f7a9d2e80
Create Date: 2026-12-12 22:40:00.000000

"""
import uuid
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd7e2b5a91c34'
down_revision: Union[str, Sequence[str], None] = 'c41f7a9d2e80'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INTERRUPTED = "Interrupted: the server restarted before this attempt finished (before the worker existed)."


def upgrade() -> None:
    """Upgrade schema.

    1. Create delivery_jobs.
    2. Give delivery_attempts a job_id / job_attempt (nullable at first).
    3. Backfill: every attempt that exists today becomes its own finished job
       with a single try, because before this phase there were no retries.
       Attempts left "pending" or "processing" belonged to the old in-memory
       background tasks, which no longer exist, so they are marked failed
       instead of being left stuck forever.
    4. Make the new columns required.
    """
    op.create_table(
        'delivery_jobs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('capture_id', sa.Integer(), nullable=False),
        sa.Column('delivery_id', sa.Uuid(), nullable=False),
        sa.Column('job_type', sa.VARCHAR(length=30), nullable=False),
        sa.Column('status', sa.VARCHAR(length=20), nullable=False),
        sa.Column('destination_url', sa.Text(), nullable=False),
        sa.Column('current_attempt', sa.Integer(), nullable=False),
        sa.Column('max_attempts', sa.Integer(), nullable=False),
        sa.Column('next_attempt_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('locked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('lock_owner', sa.String(length=200), nullable=True),
        sa.Column('encrypted_overrides', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['capture_id'], ['captures.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('delivery_id'),
    )
    op.create_index('ix_delivery_jobs_capture_id', 'delivery_jobs', ['capture_id'], unique=False)
    op.create_index(
        'ix_delivery_jobs_status_next_attempt_at', 'delivery_jobs', ['status', 'next_attempt_at'], unique=False
    )
    op.create_index(
        'ix_delivery_jobs_processing_locked_at',
        'delivery_jobs',
        ['locked_at'],
        unique=False,
        postgresql_where=sa.text("status = 'processing'"),
    )

    op.add_column('delivery_attempts', sa.Column('job_id', sa.Integer(), nullable=True))
    op.add_column('delivery_attempts', sa.Column('job_attempt', sa.Integer(), nullable=True))

    bind = op.get_bind()
    jobs = sa.table(
        'delivery_jobs',
        sa.column('id', sa.Integer), sa.column('capture_id', sa.Integer), sa.column('delivery_id', sa.Uuid),
        sa.column('job_type', sa.String), sa.column('status', sa.String), sa.column('destination_url', sa.Text),
        sa.column('current_attempt', sa.Integer), sa.column('max_attempts', sa.Integer),
        sa.column('next_attempt_at', sa.DateTime(timezone=True)), sa.column('created_at', sa.DateTime(timezone=True)),
        sa.column('updated_at', sa.DateTime(timezone=True)), sa.column('completed_at', sa.DateTime(timezone=True)),
    )
    attempts = sa.table(
        'delivery_attempts',
        sa.column('id', sa.Integer), sa.column('capture_id', sa.Integer), sa.column('kind', sa.String),
        sa.column('status', sa.String), sa.column('destination_url', sa.Text),
        sa.column('attempted_at', sa.DateTime(timezone=True)), sa.column('completed_at', sa.DateTime(timezone=True)),
        sa.column('error_message', sa.Text), sa.column('job_id', sa.Integer), sa.column('job_attempt', sa.Integer),
    )
    now = sa.func.now()
    for row in bind.execute(sa.select(
        attempts.c.id, attempts.c.capture_id, attempts.c.kind, attempts.c.status,
        attempts.c.destination_url, attempts.c.attempted_at, attempts.c.completed_at,
    )).all():
        interrupted = row.status in ('pending', 'processing')
        status = 'completed' if row.status == 'success' else 'failed'
        finished = row.completed_at or row.attempted_at
        job_id = bind.execute(
            jobs.insert().values(
                capture_id=row.capture_id,
                delivery_id=uuid.uuid4(),
                job_type='replay' if row.kind == 'replay' else 'initial_delivery',
                status=status,
                destination_url=row.destination_url,
                current_attempt=1,
                max_attempts=1,  # there were no retries before this phase
                next_attempt_at=row.attempted_at,
                created_at=row.attempted_at,
                updated_at=finished,
                completed_at=finished,
            ).returning(jobs.c.id)
        ).scalar_one()
        values = {'job_id': job_id, 'job_attempt': 1}
        if interrupted:
            values.update(status='failed', error_message=INTERRUPTED, completed_at=finished)
        bind.execute(attempts.update().where(attempts.c.id == row.id).values(**values))

    op.alter_column('delivery_attempts', 'job_id', nullable=False)
    op.alter_column('delivery_attempts', 'job_attempt', nullable=False)
    op.create_index('ix_delivery_attempts_job_id', 'delivery_attempts', ['job_id'], unique=False)
    op.create_foreign_key(
        'fk_delivery_attempts_job_id', 'delivery_attempts', 'delivery_jobs', ['job_id'], ['id'], ondelete='CASCADE'
    )
    op.create_unique_constraint('uq_delivery_job_attempt', 'delivery_attempts', ['job_id', 'job_attempt'])


def downgrade() -> None:
    """Downgrade schema. Job state is lost; attempt history is kept."""
    op.drop_constraint('uq_delivery_job_attempt', 'delivery_attempts', type_='unique')
    op.drop_constraint('fk_delivery_attempts_job_id', 'delivery_attempts', type_='foreignkey')
    op.drop_index('ix_delivery_attempts_job_id', table_name='delivery_attempts')
    op.drop_column('delivery_attempts', 'job_attempt')
    op.drop_column('delivery_attempts', 'job_id')
    op.drop_index('ix_delivery_jobs_processing_locked_at', table_name='delivery_jobs', postgresql_where=sa.text("status = 'processing'"))
    op.drop_index('ix_delivery_jobs_status_next_attempt_at', table_name='delivery_jobs')
    op.drop_index('ix_delivery_jobs_capture_id', table_name='delivery_jobs')
    op.drop_table('delivery_jobs')
