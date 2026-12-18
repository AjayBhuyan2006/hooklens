"""request search, analytics indexes and data retention

* captures.content_type (normalised media type) and captures.event_name, with
  the values of EXISTING captures filled in from their stored headers by plain
  SQL. Event names that were only in a JSON body cannot be recovered for old
  rows (the body is binary); only new captures get those.
* New indexes: captures(received_at, id) and delivery_jobs(capture_id, id) /
  (created_at). The old single-column delivery_jobs.capture_id index is dropped,
  because the new composite index starts with the same column.
* users.retention_days (nullable): a person's own retention choice.
* retention_runs: one small row per cleanup pass (counts only).

Nothing is deleted or rewritten except the two new columns.

Revision ID: a9c3e5b71d24
Revises: f1b4d7a92c60
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a9c3e5b71d24"
down_revision: str | None = "f1b4d7a92c60"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Keep in step with services/event_extraction.EVENT_HEADERS.
EVENT_HEADERS = (
    "x-github-event",
    "x-gitlab-event",
    "x-gitea-event",
    "x-gogs-event",
    "x-event-key",
    "x-shopify-topic",
    "x-wc-webhook-event",
    "x-wc-webhook-topic",
    "x-event-type",
    "x-webhook-event",
    "x-event-name",
)


def upgrade() -> None:
    op.add_column("captures", sa.Column("content_type", sa.String(length=255), nullable=True))
    op.add_column("captures", sa.Column("event_name", sa.String(length=100), nullable=True))

    op.execute(
        """
        UPDATE captures
        SET content_type = NULLIF(lower(btrim(split_part(headers ->> 'content-type', ';', 1))), '')
        WHERE headers ? 'content-type'
        """
    )
    candidates = ", ".join(f"NULLIF(btrim(headers ->> '{name}'), '')" for name in EVENT_HEADERS)
    op.execute(
        f"""
        UPDATE captures
        SET event_name = left(COALESCE({candidates}), 100)
        WHERE {" OR ".join(f"headers ? '{name}'" for name in EVENT_HEADERS)}
        """
    )

    op.create_index("ix_captures_received_at_id", "captures", ["received_at", "id"])
    op.create_index("ix_delivery_jobs_capture_id_id", "delivery_jobs", ["capture_id", "id"])
    op.create_index("ix_delivery_jobs_created_at", "delivery_jobs", ["created_at"])
    op.drop_index("ix_delivery_jobs_capture_id", table_name="delivery_jobs")

    op.add_column("users", sa.Column("retention_days", sa.Integer(), nullable=True))

    op.create_table(
        "retention_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("captures_deleted", sa.Integer(), nullable=False),
        sa.Column("attempts_deleted", sa.Integer(), nullable=False),
        sa.Column("jobs_deleted", sa.Integer(), nullable=False),
        sa.Column("skipped_unfinished", sa.Integer(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
    )
    op.create_index("ix_retention_runs_started_at", "retention_runs", ["started_at"])


def downgrade() -> None:
    op.drop_index("ix_retention_runs_started_at", table_name="retention_runs")
    op.drop_table("retention_runs")
    op.drop_column("users", "retention_days")
    op.create_index("ix_delivery_jobs_capture_id", "delivery_jobs", ["capture_id"])
    op.drop_index("ix_delivery_jobs_created_at", table_name="delivery_jobs")
    op.drop_index("ix_delivery_jobs_capture_id_id", table_name="delivery_jobs")
    op.drop_index("ix_captures_received_at_id", table_name="captures")
    op.drop_column("captures", "event_name")
    op.drop_column("captures", "content_type")
