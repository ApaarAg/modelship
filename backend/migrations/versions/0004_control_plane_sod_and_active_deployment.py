"""Add partial unique active deployment index and server-side approval requests table."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_control_plane_sod_and_active_deployment"
down_revision: str | Sequence[str] | None = "0003_control_plane_tables"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        # Widen legacy VARCHAR(32) version_num before recording the 44-char 0004 revision ID.
        op.execute("ALTER TABLE alembic_version ALTER COLUMN version_num TYPE VARCHAR(128)")

    op.create_index(
        "uq_deployments_env_active",
        "deployments",
        ["environment"],
        unique=True,
        sqlite_where=sa.text("status = 'ACTIVE'"),
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )

    op.create_table(
        "cp_approval_requests",
        sa.Column("request_id", sa.String(length=128), nullable=False),
        sa.Column("action_type", sa.String(length=32), nullable=False),
        sa.Column("target_release_id", sa.String(length=128), nullable=False),
        sa.Column("target_environment", sa.String(length=64), nullable=False),
        sa.Column("requested_by_user_id", sa.String(length=128), nullable=False),
        sa.Column("requested_by_username", sa.String(length=128), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("consumed_resource_id", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "action_type IN ('PROMOTION', 'ROLLBACK')",
            name="ck_cp_approval_action_type",
        ),
        sa.CheckConstraint(
            "status IN ('PENDING', 'CONSUMED', 'REVOKED')",
            name="ck_cp_approval_status",
        ),
        sa.ForeignKeyConstraint(
            ["target_release_id"],
            ["cp_releases.release_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("request_id"),
    )
    op.create_index(
        "ix_cp_approval_requests_action_type",
        "cp_approval_requests",
        ["action_type"],
    )
    op.create_index(
        "ix_cp_approval_requests_target_environment",
        "cp_approval_requests",
        ["target_environment"],
    )
    op.create_index(
        "ix_cp_approval_requests_requested_by_user_id",
        "cp_approval_requests",
        ["requested_by_user_id"],
    )
    op.create_index(
        "ix_cp_approval_requests_status",
        "cp_approval_requests",
        ["status"],
    )
    op.create_index(
        "ix_cp_approval_target_status",
        "cp_approval_requests",
        ["target_release_id", "target_environment", "status"],
    )


def downgrade() -> None:
    op.drop_index("ix_cp_approval_target_status", table_name="cp_approval_requests")
    op.drop_index("ix_cp_approval_requests_status", table_name="cp_approval_requests")
    op.drop_index("ix_cp_approval_requests_requested_by_user_id", table_name="cp_approval_requests")
    op.drop_index("ix_cp_approval_requests_target_environment", table_name="cp_approval_requests")
    op.drop_index("ix_cp_approval_requests_action_type", table_name="cp_approval_requests")
    op.drop_table("cp_approval_requests")
    op.drop_index("uq_deployments_env_active", table_name="deployments")
