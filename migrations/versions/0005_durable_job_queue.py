"""Upgrade cp_background_jobs to durable PostgreSQL job queue with leases and retries."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_durable_job_queue"
down_revision: str | Sequence[str] | None = "0004_control_plane_sod_and_active_deployment"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _json_col_type() -> sa.JSON:
    return sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    with op.batch_alter_table("cp_background_jobs") as batch_op:
        batch_op.add_column(
            sa.Column("payload", _json_col_type(), nullable=False, server_default=sa.text("'{}'"))
        )
        batch_op.add_column(sa.Column("error_code", sa.String(length=128), nullable=True))
        batch_op.add_column(
            sa.Column("attempt_count", sa.Integer(), nullable=False, server_default=sa.text("0"))
        )
        batch_op.add_column(
            sa.Column("max_attempts", sa.Integer(), nullable=False, server_default=sa.text("3"))
        )
        batch_op.add_column(sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("worker_id", sa.String(length=128), nullable=True))
        batch_op.add_column(
            sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True)
        )
        batch_op.add_column(sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("idempotency_key", sa.String(length=128), nullable=True))

    op.execute(
        sa.text(
            "UPDATE cp_background_jobs SET scheduled_at = created_at WHERE scheduled_at IS NULL"
        )
    )
    with op.batch_alter_table("cp_background_jobs") as batch_op:
        batch_op.alter_column(
            "scheduled_at",
            existing_type=sa.DateTime(timezone=True),
            nullable=False,
        )

    op.create_index(
        "uq_cp_jobs_idempotency_key",
        "cp_background_jobs",
        ["idempotency_key"],
        unique=True,
        sqlite_where=sa.text("idempotency_key IS NOT NULL"),
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )
    op.create_index(
        "ix_cp_jobs_claimable",
        "cp_background_jobs",
        ["status", "scheduled_at"],
    )
    op.create_index(
        "ix_cp_jobs_lease_expires",
        "cp_background_jobs",
        ["status", "lease_expires_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_cp_jobs_lease_expires", table_name="cp_background_jobs")
    op.drop_index("ix_cp_jobs_claimable", table_name="cp_background_jobs")
    op.drop_index("uq_cp_jobs_idempotency_key", table_name="cp_background_jobs")

    with op.batch_alter_table("cp_background_jobs") as batch_op:
        batch_op.drop_column("idempotency_key")
        batch_op.drop_column("heartbeat_at")
        batch_op.drop_column("lease_expires_at")
        batch_op.drop_column("worker_id")
        batch_op.drop_column("scheduled_at")
        batch_op.drop_column("max_attempts")
        batch_op.drop_column("attempt_count")
        batch_op.drop_column("error_code")
        batch_op.drop_column("payload")
