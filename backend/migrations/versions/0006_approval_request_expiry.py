"""Add expires_at TTL column and index to cp_approval_requests."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_approval_request_expiry"
down_revision: str | Sequence[str] | None = "0005_durable_job_queue"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("cp_approval_requests") as batch_op:
        batch_op.add_column(sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))

    op.execute(
        sa.text("UPDATE cp_approval_requests SET expires_at = created_at WHERE expires_at IS NULL")
    )
    with op.batch_alter_table("cp_approval_requests") as batch_op:
        batch_op.alter_column(
            "expires_at",
            existing_type=sa.DateTime(timezone=True),
            nullable=False,
        )

    op.create_index(
        "ix_cp_approval_requests_expires_at",
        "cp_approval_requests",
        ["expires_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_cp_approval_requests_expires_at", table_name="cp_approval_requests")
    with op.batch_alter_table("cp_approval_requests") as batch_op:
        batch_op.drop_column("expires_at")
