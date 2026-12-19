"""Add Control Plane metadata, RBAC, rollback execution, background job, and audit tables."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_control_plane_tables"
down_revision: str | Sequence[str] | None = "0002_monitoring_tables"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _json_col_type() -> sa.JSON:
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "cp_users",
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column("username", sa.String(length=128), nullable=False),
        sa.Column("email", sa.String(length=256), nullable=True),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("role IN ('viewer', 'operator', 'approver')", name="ck_cp_users_role"),
        sa.PrimaryKeyConstraint("user_id"),
        sa.UniqueConstraint("email"),
        sa.UniqueConstraint("username"),
    )
    op.create_index("ix_cp_users_role", "cp_users", ["role"])
    op.create_index("ix_cp_users_username", "cp_users", ["username"], unique=True)

    op.create_table(
        "cp_refresh_sessions",
        sa.Column("session_id", sa.String(length=128), nullable=False),
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("user_agent", sa.String(length=256), nullable=True),
        sa.Column("ip_hash", sa.String(length=64), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["cp_users.user_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("session_id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index(
        "ix_cp_refresh_user_revoked",
        "cp_refresh_sessions",
        ["user_id", "revoked_at"],
    )

    op.create_table(
        "cp_models",
        sa.Column("model_id", sa.String(length=128), nullable=False),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("framework", sa.String(length=64), nullable=False),
        sa.Column("task", sa.String(length=64), nullable=False),
        sa.Column("latest_version", sa.String(length=64), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("model_id"),
        sa.UniqueConstraint("name"),
    )
    op.create_index("ix_cp_models_name", "cp_models", ["name"], unique=True)
    op.create_index("ix_cp_models_task", "cp_models", ["task"])

    op.create_table(
        "cp_experiment_runs",
        sa.Column("run_id", sa.String(length=128), nullable=False),
        sa.Column("experiment_name", sa.String(length=256), nullable=False),
        sa.Column("model_id", sa.String(length=128), nullable=False),
        sa.Column("architecture", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("mlflow_run_id", sa.String(length=128), nullable=True),
        sa.Column("checkpoint_sha256", sa.String(length=64), nullable=True),
        sa.Column("artifact_uri", sa.String(length=512), nullable=False),
        sa.Column("hyperparameters_json", _json_col_type(), nullable=False),
        sa.Column("metrics_json", _json_col_type(), nullable=False),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('COMPLETED', 'FAILED', 'RUNNING')",
            name="ck_cp_runs_status",
        ),
        sa.ForeignKeyConstraint(["model_id"], ["cp_models.model_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("run_id"),
    )
    op.create_index("ix_cp_experiment_runs_architecture", "cp_experiment_runs", ["architecture"])
    op.create_index(
        "ix_cp_experiment_runs_experiment_name", "cp_experiment_runs", ["experiment_name"]
    )
    op.create_index("ix_cp_experiment_runs_mlflow_run_id", "cp_experiment_runs", ["mlflow_run_id"])
    op.create_index("ix_cp_experiment_runs_model_id", "cp_experiment_runs", ["model_id"])
    op.create_index("ix_cp_experiment_runs_status", "cp_experiment_runs", ["status"])
    op.create_index(
        "ix_cp_runs_exp_created",
        "cp_experiment_runs",
        ["experiment_name", "created_at"],
    )

    op.create_table(
        "cp_candidates",
        sa.Column("candidate_id", sa.String(length=128), nullable=False),
        sa.Column("model_id", sa.String(length=128), nullable=False),
        sa.Column("run_id", sa.String(length=128), nullable=True),
        sa.Column("model_version", sa.String(length=64), nullable=False),
        sa.Column("architecture", sa.String(length=128), nullable=False),
        sa.Column("framework", sa.String(length=64), nullable=False),
        sa.Column("checkpoint_sha256", sa.String(length=64), nullable=False),
        sa.Column("manifest_sha256", sa.String(length=64), nullable=False),
        sa.Column("artifact_uri", sa.String(length=512), nullable=False),
        sa.Column("verification_passed", sa.Boolean(), nullable=True),
        sa.Column("gate_decision", sa.String(length=32), nullable=False),
        sa.Column("verification_payload", _json_col_type(), nullable=True),
        sa.Column("gate_report_payload", _json_col_type(), nullable=True),
        sa.Column("model_metadata_payload", _json_col_type(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "gate_decision IN ('PENDING', 'PASS', 'FAIL', 'INCOMPLETE')",
            name="ck_cp_candidates_gate_decision",
        ),
        sa.ForeignKeyConstraint(["model_id"], ["cp_models.model_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["run_id"], ["cp_experiment_runs.run_id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("candidate_id"),
    )
    op.create_index("ix_cp_candidates_gate_decision", "cp_candidates", ["gate_decision"])
    op.create_index("ix_cp_candidates_run_id", "cp_candidates", ["run_id"])
    op.create_index("ix_cp_candidates_model_created", "cp_candidates", ["model_id", "created_at"])

    op.create_table(
        "cp_releases",
        sa.Column("release_id", sa.String(length=128), nullable=False),
        sa.Column("candidate_id", sa.String(length=128), nullable=False),
        sa.Column("model_id", sa.String(length=128), nullable=False),
        sa.Column("release_version", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("receipt_sha256", sa.String(length=64), nullable=False),
        sa.Column("artifact_sha256", sa.String(length=64), nullable=False),
        sa.Column("previous_release_id", sa.String(length=128), nullable=True),
        sa.Column("signed_key_id", sa.String(length=128), nullable=True),
        sa.Column("signature_status", sa.String(length=32), nullable=True),
        sa.Column("artifact_uri", sa.String(length=512), nullable=False),
        sa.Column("receipt_payload", _json_col_type(), nullable=False),
        sa.Column("created_by", sa.String(length=128), nullable=True),
        sa.Column("revoked_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('CREATED', 'VERIFIED', 'ACTIVE', 'SUPERSEDED', 'REVOKED')",
            name="ck_cp_releases_status",
        ),
        sa.ForeignKeyConstraint(["candidate_id"], ["cp_candidates.candidate_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["model_id"], ["cp_models.model_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("release_id"),
        sa.UniqueConstraint("model_id", "release_version", name="uq_cp_releases_model_version"),
        sa.UniqueConstraint("receipt_sha256"),
    )
    op.create_index("ix_cp_releases_candidate_id", "cp_releases", ["candidate_id"])
    op.create_index("ix_cp_releases_model_id", "cp_releases", ["model_id"])
    op.create_index("ix_cp_releases_status_created", "cp_releases", ["status", "created_at"])

    op.create_table(
        "cp_promotions",
        sa.Column("promotion_id", sa.String(length=128), nullable=False),
        sa.Column("release_id", sa.String(length=128), nullable=False),
        sa.Column("target_environment", sa.String(length=64), nullable=False),
        sa.Column("decision", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("requested_by", sa.String(length=128), nullable=False),
        sa.Column("approved_by", sa.String(length=128), nullable=False),
        sa.Column("executed_by", sa.String(length=128), nullable=False),
        sa.Column("authorization_sha256", sa.String(length=64), nullable=False),
        sa.Column("payload", _json_col_type(), nullable=False),
        sa.Column("authorized_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("decision IN ('APPROVED', 'REJECTED')", name="ck_cp_promotions_decision"),
        sa.ForeignKeyConstraint(["release_id"], ["cp_releases.release_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("promotion_id"),
    )
    op.create_index(
        "ix_cp_promotions_target_environment", "cp_promotions", ["target_environment"]
    )
    op.create_index("ix_cp_promotions_rel_env", "cp_promotions", ["release_id", "target_environment"])

    op.create_table(
        "cp_exports",
        sa.Column("export_id", sa.String(length=128), nullable=False),
        sa.Column("release_id", sa.String(length=128), nullable=False),
        sa.Column("exported_format", sa.String(length=32), nullable=False),
        sa.Column("exported_sha256", sa.String(length=64), nullable=False),
        sa.Column("validation_status", sa.String(length=32), nullable=False),
        sa.Column("max_abs_error", sa.Float(), nullable=True),
        sa.Column("artifact_uri", sa.String(length=512), nullable=False),
        sa.Column("record_payload", _json_col_type(), nullable=False),
        sa.Column("exported_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("validation_status IN ('VALID', 'INVALID')", name="ck_cp_exports_status"),
        sa.ForeignKeyConstraint(["release_id"], ["cp_releases.release_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("export_id"),
    )
    op.create_index("ix_cp_exports_release_id", "cp_exports", ["release_id"])
    op.create_index("ix_cp_exports_validation_status", "cp_exports", ["validation_status"])

    op.create_table(
        "cp_deployment_packages",
        sa.Column("package_id", sa.String(length=128), nullable=False),
        sa.Column("release_id", sa.String(length=128), nullable=False),
        sa.Column("export_id", sa.String(length=128), nullable=False),
        sa.Column("promotion_id", sa.String(length=128), nullable=False),
        sa.Column("environment", sa.String(length=64), nullable=False),
        sa.Column("model_sha256", sa.String(length=64), nullable=False),
        sa.Column("manifest_sha256", sa.String(length=64), nullable=False),
        sa.Column("artifact_uri", sa.String(length=512), nullable=False),
        sa.Column("manifest_payload", _json_col_type(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["export_id"], ["cp_exports.export_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["promotion_id"], ["cp_promotions.promotion_id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["release_id"], ["cp_releases.release_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("package_id"),
    )
    op.create_index("ix_cp_deployment_packages_release_id", "cp_deployment_packages", ["release_id"])
    op.create_index(
        "ix_cp_packages_env_created", "cp_deployment_packages", ["environment", "created_at"]
    )

    op.create_table(
        "cp_rollback_records",
        sa.Column("rollback_id", sa.String(length=128), nullable=False),
        sa.Column("target_environment", sa.String(length=64), nullable=False),
        sa.Column("current_active_release_id", sa.String(length=128), nullable=True),
        sa.Column("target_release_id", sa.String(length=128), nullable=False),
        sa.Column("previous_deployment_id", sa.String(length=128), nullable=True),
        sa.Column("executed_deployment_id", sa.String(length=128), nullable=True),
        sa.Column("auth_status", sa.String(length=32), nullable=False),
        sa.Column("execution_status", sa.String(length=32), nullable=False),
        sa.Column("requested_by", sa.String(length=128), nullable=False),
        sa.Column("approved_by", sa.String(length=128), nullable=False),
        sa.Column("executed_by", sa.String(length=128), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("authorization_sha256", sa.String(length=64), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("payload", _json_col_type(), nullable=False),
        sa.Column("authorized_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "auth_status IN ('APPROVED', 'REVOKED', 'CONSUMED')",
            name="ck_cp_rollback_auth_status",
        ),
        sa.CheckConstraint(
            "execution_status IN ('NOT_EXECUTED', 'IN_PROGRESS', 'SUCCEEDED', 'FAILED')",
            name="ck_cp_rollback_exec_status",
        ),
        sa.ForeignKeyConstraint(
            ["executed_deployment_id"], ["deployments.deployment_id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["previous_deployment_id"], ["deployments.deployment_id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["target_release_id"], ["cp_releases.release_id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("rollback_id"),
    )
    op.create_index("ix_cp_rollback_records_auth_status", "cp_rollback_records", ["auth_status"])
    op.create_index(
        "ix_cp_rollback_records_execution_status", "cp_rollback_records", ["execution_status"]
    )
    op.create_index(
        "ix_cp_rollback_records_target_release_id", "cp_rollback_records", ["target_release_id"]
    )
    op.create_index(
        "ix_cp_rollback_env_auth_at",
        "cp_rollback_records",
        ["target_environment", "authorized_at"],
    )
    op.create_index(
        "uq_cp_rollback_env_in_progress",
        "cp_rollback_records",
        ["target_environment"],
        unique=True,
        sqlite_where=sa.text("execution_status = 'IN_PROGRESS'"),
        postgresql_where=sa.text("execution_status = 'IN_PROGRESS'"),
    )

    op.create_table(
        "cp_background_jobs",
        sa.Column("job_id", sa.String(length=128), nullable=False),
        sa.Column("job_type", sa.String(length=64), nullable=False),
        sa.Column("resource_id", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("actor_id", sa.String(length=128), nullable=False),
        sa.Column("result_payload", _json_col_type(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED')",
            name="ck_cp_jobs_status",
        ),
        sa.PrimaryKeyConstraint("job_id"),
    )
    op.create_index("ix_cp_background_jobs_job_type", "cp_background_jobs", ["job_type"])
    op.create_index("ix_cp_background_jobs_status", "cp_background_jobs", ["status"])
    op.create_index(
        "ix_cp_jobs_resource_status", "cp_background_jobs", ["resource_id", "status"]
    )

    op.create_table(
        "cp_audit_logs",
        sa.Column("event_id", sa.String(length=128), nullable=False),
        sa.Column("actor_id", sa.String(length=128), nullable=False),
        sa.Column("actor_role", sa.String(length=32), nullable=True),
        sa.Column("action", sa.String(length=128), nullable=False),
        sa.Column("resource_type", sa.String(length=64), nullable=False),
        sa.Column("resource_id", sa.String(length=128), nullable=True),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("request_id", sa.String(length=128), nullable=False),
        sa.Column("details_json", _json_col_type(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "outcome IN ('SUCCESS', 'DENIED', 'FAILED')",
            name="ck_cp_audit_outcome",
        ),
        sa.PrimaryKeyConstraint("event_id"),
    )
    op.create_index("ix_cp_audit_logs_occurred_at", "cp_audit_logs", ["occurred_at"])
    op.create_index("ix_cp_audit_logs_outcome", "cp_audit_logs", ["outcome"])
    op.create_index("ix_cp_audit_logs_request_id", "cp_audit_logs", ["request_id"])
    op.create_index("ix_cp_audit_logs_resource_id", "cp_audit_logs", ["resource_id"])
    op.create_index("ix_cp_audit_logs_resource_type", "cp_audit_logs", ["resource_type"])
    op.create_index("ix_cp_audit_action_at", "cp_audit_logs", ["action", "occurred_at"])
    op.create_index("ix_cp_audit_actor_at", "cp_audit_logs", ["actor_id", "occurred_at"])


def downgrade() -> None:
    op.drop_index("ix_cp_audit_actor_at", table_name="cp_audit_logs")
    op.drop_index("ix_cp_audit_action_at", table_name="cp_audit_logs")
    op.drop_index("ix_cp_audit_logs_resource_type", table_name="cp_audit_logs")
    op.drop_index("ix_cp_audit_logs_resource_id", table_name="cp_audit_logs")
    op.drop_index("ix_cp_audit_logs_request_id", table_name="cp_audit_logs")
    op.drop_index("ix_cp_audit_logs_outcome", table_name="cp_audit_logs")
    op.drop_index("ix_cp_audit_logs_occurred_at", table_name="cp_audit_logs")
    op.drop_table("cp_audit_logs")

    op.drop_index("ix_cp_jobs_resource_status", table_name="cp_background_jobs")
    op.drop_index("ix_cp_background_jobs_status", table_name="cp_background_jobs")
    op.drop_index("ix_cp_background_jobs_job_type", table_name="cp_background_jobs")
    op.drop_table("cp_background_jobs")

    op.drop_index("uq_cp_rollback_env_in_progress", table_name="cp_rollback_records")
    op.drop_index("ix_cp_rollback_env_auth_at", table_name="cp_rollback_records")
    op.drop_index("ix_cp_rollback_records_target_release_id", table_name="cp_rollback_records")
    op.drop_index("ix_cp_rollback_records_execution_status", table_name="cp_rollback_records")
    op.drop_index("ix_cp_rollback_records_auth_status", table_name="cp_rollback_records")
    op.drop_table("cp_rollback_records")

    op.drop_index("ix_cp_packages_env_created", table_name="cp_deployment_packages")
    op.drop_index("ix_cp_deployment_packages_release_id", table_name="cp_deployment_packages")
    op.drop_table("cp_deployment_packages")

    op.drop_index("ix_cp_exports_validation_status", table_name="cp_exports")
    op.drop_index("ix_cp_exports_release_id", table_name="cp_exports")
    op.drop_table("cp_exports")

    op.drop_index("ix_cp_promotions_rel_env", table_name="cp_promotions")
    op.drop_index("ix_cp_promotions_target_environment", table_name="cp_promotions")
    op.drop_table("cp_promotions")

    op.drop_index("ix_cp_releases_status_created", table_name="cp_releases")
    op.drop_index("ix_cp_releases_model_id", table_name="cp_releases")
    op.drop_index("ix_cp_releases_candidate_id", table_name="cp_releases")
    op.drop_table("cp_releases")

    op.drop_index("ix_cp_candidates_model_created", table_name="cp_candidates")
    op.drop_index("ix_cp_candidates_run_id", table_name="cp_candidates")
    op.drop_index("ix_cp_candidates_gate_decision", table_name="cp_candidates")
    op.drop_table("cp_candidates")

    op.drop_index("ix_cp_runs_exp_created", table_name="cp_experiment_runs")
    op.drop_index("ix_cp_experiment_runs_status", table_name="cp_experiment_runs")
    op.drop_index("ix_cp_experiment_runs_model_id", table_name="cp_experiment_runs")
    op.drop_index("ix_cp_experiment_runs_mlflow_run_id", table_name="cp_experiment_runs")
    op.drop_index("ix_cp_experiment_runs_experiment_name", table_name="cp_experiment_runs")
    op.drop_index("ix_cp_experiment_runs_architecture", table_name="cp_experiment_runs")
    op.drop_table("cp_experiment_runs")

    op.drop_index("ix_cp_models_task", table_name="cp_models")
    op.drop_index("ix_cp_models_name", table_name="cp_models")
    op.drop_table("cp_models")

    op.drop_index("ix_cp_refresh_user_revoked", table_name="cp_refresh_sessions")
    op.drop_table("cp_refresh_sessions")

    op.drop_index("ix_cp_users_username", table_name="cp_users")
    op.drop_index("ix_cp_users_role", table_name="cp_users")
    op.drop_table("cp_users")
