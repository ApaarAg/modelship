"""Add shared rate-limit event table and job metric counter table."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007_shared_rate_limit_and_job_metrics"
down_revision: str | Sequence[str] | None = "0006_approval_request_expiry"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    id_type = sa.Integer().with_variant(sa.BigInteger(), "postgresql")
    op.create_table(
        "cp_rate_limit_events",
        sa.Column("event_id", id_type, primary_key=True, autoincrement=True),
        sa.Column("bucket_key", sa.String(length=256), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_cp_rate_limit_bucket_created",
        "cp_rate_limit_events",
        ["bucket_key", "created_at"],
    )

    op.create_table(
        "cp_job_metric_counters",
        sa.Column("metric_name", sa.String(length=128), primary_key=True),
        sa.Column("label_key", sa.String(length=128), primary_key=True),
        sa.Column("value", id_type, nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("cp_job_metric_counters")
    op.drop_index("ix_cp_rate_limit_bucket_created", table_name="cp_rate_limit_events")
    op.drop_table("cp_rate_limit_events")
