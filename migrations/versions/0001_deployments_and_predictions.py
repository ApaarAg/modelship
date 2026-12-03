"""Create initial deployments and predictions tables."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_deployments_and_predictions"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "deployments",
        sa.Column("deployment_id", sa.String(length=128), nullable=False),
        sa.Column("release_id", sa.String(length=128), nullable=False),
        sa.Column("export_id", sa.String(length=128), nullable=False),
        sa.Column("promotion_id", sa.String(length=128), nullable=False),
        sa.Column("environment", sa.String(length=64), nullable=False),
        sa.Column("package_digest_sha256", sa.String(length=64), nullable=False),
        sa.Column("runtime_backend", sa.String(length=64), nullable=False),
        sa.Column("runtime_version", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("previous_deployment_id", sa.String(length=128), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column(
            "deployment_metadata",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('PENDING', 'DEPLOYING', 'ACTIVE', 'FAILED', 'SUPERSEDED')",
            name="ck_deployments_status",
        ),
        sa.ForeignKeyConstraint(
            ["previous_deployment_id"],
            ["deployments.deployment_id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("deployment_id"),
    )
    op.create_index("ix_deployments_environment", "deployments", ["environment"])
    op.create_index("ix_deployments_promotion_id", "deployments", ["promotion_id"])
    op.create_index("ix_deployments_release_id", "deployments", ["release_id"])
    op.create_index("ix_deployments_status", "deployments", ["status"])
    op.create_index("ix_deployments_env_status", "deployments", ["environment", "status"])

    op.create_table(
        "predictions",
        sa.Column("prediction_id", sa.String(length=128), nullable=False),
        sa.Column("deployment_id", sa.String(length=128), nullable=False),
        sa.Column("release_id", sa.String(length=128), nullable=False),
        sa.Column("model_version", sa.String(length=64), nullable=False),
        sa.Column("request_id", sa.String(length=128), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("latency_ms", sa.Float(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("batch_size", sa.Integer(), nullable=False),
        sa.Column("error_category", sa.String(length=128), nullable=True),
        sa.CheckConstraint("status IN ('SUCCESS', 'ERROR')", name="ck_predictions_status"),
        sa.CheckConstraint("latency_ms >= 0.0", name="ck_predictions_latency_nonneg"),
        sa.CheckConstraint("batch_size >= 1", name="ck_predictions_batch_ge_one"),
        sa.ForeignKeyConstraint(
            ["deployment_id"],
            ["deployments.deployment_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("prediction_id"),
    )
    op.create_index("ix_predictions_deployment_id", "predictions", ["deployment_id"])
    op.create_index("ix_predictions_release_id", "predictions", ["release_id"])
    op.create_index("ix_predictions_request_id", "predictions", ["request_id"])
    op.create_index("ix_predictions_requested_at", "predictions", ["requested_at"])
    op.create_index(
        "ix_predictions_deploy_req_at",
        "predictions",
        ["deployment_id", "requested_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_predictions_deploy_req_at", table_name="predictions")
    op.drop_index("ix_predictions_requested_at", table_name="predictions")
    op.drop_index("ix_predictions_request_id", table_name="predictions")
    op.drop_index("ix_predictions_release_id", table_name="predictions")
    op.drop_index("ix_predictions_deployment_id", table_name="predictions")
    op.drop_table("predictions")

    op.drop_index("ix_deployments_env_status", table_name="deployments")
    op.drop_index("ix_deployments_status", table_name="deployments")
    op.drop_index("ix_deployments_release_id", table_name="deployments")
    op.drop_index("ix_deployments_promotion_id", table_name="deployments")
    op.drop_index("ix_deployments_environment", table_name="deployments")
    op.drop_table("deployments")
