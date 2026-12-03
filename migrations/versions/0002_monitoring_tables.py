"""Add monitoring snapshots, prediction outcomes, drift, labels, performance, and alerts."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_monitoring_tables"
down_revision: str | Sequence[str] | None = "0001_deployments_and_predictions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _json_col_type() -> sa.JSON:
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "prediction_outcomes",
        sa.Column("prediction_id", sa.String(length=128), nullable=False),
        sa.Column("sample_index", sa.Integer(), nullable=False),
        sa.Column("deployment_id", sa.String(length=128), nullable=False),
        sa.Column("task", sa.String(length=64), nullable=False),
        sa.Column("predicted_value", _json_col_type(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("sample_index >= 0", name="ck_prediction_outcomes_idx_nonneg"),
        sa.ForeignKeyConstraint(
            ["prediction_id"],
            ["predictions.prediction_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["deployment_id"],
            ["deployments.deployment_id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("prediction_id", "sample_index"),
    )
    op.create_index(
        "ix_prediction_outcomes_deployment_id",
        "prediction_outcomes",
        ["deployment_id"],
    )

    op.create_table(
        "monitoring_snapshots",
        sa.Column("snapshot_id", sa.String(length=128), nullable=False),
        sa.Column("deployment_id", sa.String(length=128), nullable=False),
        sa.Column("release_id", sa.String(length=128), nullable=False),
        sa.Column("environment", sa.String(length=64), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("total_requests", sa.BigInteger(), nullable=False),
        sa.Column("successful_predictions", sa.BigInteger(), nullable=False),
        sa.Column("failed_predictions", sa.BigInteger(), nullable=False),
        sa.Column("persistence_failures", sa.BigInteger(), nullable=False),
        sa.Column("error_rate", sa.Float(), nullable=False),
        sa.Column("throughput_rps", sa.Float(), nullable=False),
        sa.Column("latency_p50_ms", sa.Float(), nullable=True),
        sa.Column("latency_p95_ms", sa.Float(), nullable=True),
        sa.Column("latency_p99_ms", sa.Float(), nullable=True),
        sa.Column("deployment_available", sa.Boolean(), nullable=False),
        sa.Column("metrics_payload", _json_col_type(), nullable=False),
        sa.Column("input_summary", _json_col_type(), nullable=True),
        sa.Column("prediction_summary", _json_col_type(), nullable=True),
        sa.CheckConstraint("total_requests >= 0", name="ck_mon_snapshots_total_req"),
        sa.CheckConstraint("successful_predictions >= 0", name="ck_mon_snapshots_succ"),
        sa.CheckConstraint("failed_predictions >= 0", name="ck_mon_snapshots_fail"),
        sa.CheckConstraint("persistence_failures >= 0", name="ck_mon_snapshots_pers_fail"),
        sa.ForeignKeyConstraint(
            ["deployment_id"],
            ["deployments.deployment_id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("snapshot_id"),
    )
    op.create_index("ix_monitoring_snapshots_release_id", "monitoring_snapshots", ["release_id"])
    op.create_index(
        "ix_mon_snapshots_deploy_captured",
        "monitoring_snapshots",
        ["deployment_id", "captured_at"],
    )
    op.create_index(
        "ix_mon_snapshots_env_captured",
        "monitoring_snapshots",
        ["environment", "captured_at"],
    )

    op.create_table(
        "drift_evaluations",
        sa.Column("evaluation_id", sa.String(length=128), nullable=False),
        sa.Column("deployment_id", sa.String(length=128), nullable=False),
        sa.Column("release_id", sa.String(length=128), nullable=False),
        sa.Column("drift_scope", sa.String(length=32), nullable=False),
        sa.Column("reference_id", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("sample_count", sa.Integer(), nullable=False),
        sa.Column("reference_sample_count", sa.Integer(), nullable=False),
        sa.Column("max_psi", sa.Float(), nullable=True),
        sa.Column("min_p_value", sa.Float(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("result_payload", _json_col_type(), nullable=False),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("drift_scope IN ('INPUT', 'PREDICTION')", name="ck_drift_scope"),
        sa.CheckConstraint(
            "status IN ('NORMAL', 'WARNING', 'CRITICAL', 'INSUFFICIENT_DATA', 'INVALID')",
            name="ck_drift_status",
        ),
        sa.CheckConstraint("sample_count >= 0", name="ck_drift_sample_count"),
        sa.ForeignKeyConstraint(
            ["deployment_id"],
            ["deployments.deployment_id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("evaluation_id"),
        sa.UniqueConstraint("deployment_id", "idempotency_key", name="uq_drift_deploy_idemp"),
    )
    op.create_index("ix_drift_evaluations_release_id", "drift_evaluations", ["release_id"])
    op.create_index("ix_drift_evaluations_status", "drift_evaluations", ["status"])
    op.create_index(
        "ix_drift_deploy_scope_eval",
        "drift_evaluations",
        ["deployment_id", "drift_scope", "evaluated_at"],
    )

    op.create_table(
        "ground_truth_labels",
        sa.Column("label_id", sa.String(length=128), nullable=False),
        sa.Column("prediction_id", sa.String(length=128), nullable=False),
        sa.Column("sample_index", sa.Integer(), nullable=False),
        sa.Column("deployment_id", sa.String(length=128), nullable=False),
        sa.Column("release_id", sa.String(length=128), nullable=False),
        sa.Column("task", sa.String(length=64), nullable=False),
        sa.Column("true_label", _json_col_type(), nullable=False),
        sa.Column("label_source", sa.String(length=64), nullable=False),
        sa.Column("label_metadata", _json_col_type(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("sample_index >= 0", name="ck_gt_labels_idx_nonneg"),
        sa.ForeignKeyConstraint(
            ["prediction_id"],
            ["predictions.prediction_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["deployment_id"],
            ["deployments.deployment_id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("label_id"),
        sa.UniqueConstraint("prediction_id", "sample_index", name="uq_gt_labels_pred_sample"),
    )
    op.create_index(
        "ix_ground_truth_labels_prediction_id", "ground_truth_labels", ["prediction_id"]
    )
    op.create_index("ix_ground_truth_labels_release_id", "ground_truth_labels", ["release_id"])
    op.create_index(
        "ix_gt_labels_deploy_rec_at",
        "ground_truth_labels",
        ["deployment_id", "recorded_at"],
    )

    op.create_table(
        "performance_evaluations",
        sa.Column("perf_eval_id", sa.String(length=128), nullable=False),
        sa.Column("deployment_id", sa.String(length=128), nullable=False),
        sa.Column("release_id", sa.String(length=128), nullable=False),
        sa.Column("task", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("labeled_count", sa.Integer(), nullable=False),
        sa.Column("result_payload", _json_col_type(), nullable=False),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('OK', 'INSUFFICIENT_DATA', 'INVALID')",
            name="ck_perf_eval_status",
        ),
        sa.CheckConstraint("labeled_count >= 0", name="ck_perf_eval_labeled_nonneg"),
        sa.ForeignKeyConstraint(
            ["deployment_id"],
            ["deployments.deployment_id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("perf_eval_id"),
    )
    op.create_index(
        "ix_performance_evaluations_release_id", "performance_evaluations", ["release_id"]
    )
    op.create_index("ix_performance_evaluations_status", "performance_evaluations", ["status"])
    op.create_index(
        "ix_perf_eval_deploy_at",
        "performance_evaluations",
        ["deployment_id", "evaluated_at"],
    )

    op.create_table(
        "monitoring_alerts",
        sa.Column("alert_id", sa.String(length=128), nullable=False),
        sa.Column("dedupe_key", sa.String(length=256), nullable=False),
        sa.Column("deployment_id", sa.String(length=128), nullable=False),
        sa.Column("environment", sa.String(length=64), nullable=False),
        sa.Column("release_id", sa.String(length=128), nullable=False),
        sa.Column("rule_type", sa.String(length=64), nullable=False),
        sa.Column("severity", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("recommendation", sa.Text(), nullable=False),
        sa.Column("metric_name", sa.String(length=128), nullable=False),
        sa.Column("metric_value", sa.Float(), nullable=True),
        sa.Column("threshold_value", sa.Float(), nullable=True),
        sa.Column("context", _json_col_type(), nullable=False),
        sa.Column("triggered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("occurrence_count", sa.Integer(), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolution_note", sa.Text(), nullable=True),
        sa.CheckConstraint("severity IN ('WARNING', 'CRITICAL')", name="ck_mon_alerts_severity"),
        sa.CheckConstraint("status IN ('OPEN', 'RESOLVED')", name="ck_mon_alerts_status"),
        sa.CheckConstraint("occurrence_count >= 1", name="ck_mon_alerts_occ_ge_one"),
        sa.ForeignKeyConstraint(
            ["deployment_id"],
            ["deployments.deployment_id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("alert_id"),
    )
    op.create_index("ix_monitoring_alerts_environment", "monitoring_alerts", ["environment"])
    op.create_index("ix_monitoring_alerts_release_id", "monitoring_alerts", ["release_id"])
    op.create_index(
        "ix_mon_alerts_deploy_status",
        "monitoring_alerts",
        ["deployment_id", "status", "last_seen_at"],
    )
    op.create_index(
        "uq_monitoring_alerts_open_dedupe",
        "monitoring_alerts",
        ["deployment_id", "dedupe_key"],
        unique=True,
        sqlite_where=sa.text("status = 'OPEN'"),
        postgresql_where=sa.text("status = 'OPEN'"),
    )


def downgrade() -> None:
    op.drop_index("uq_monitoring_alerts_open_dedupe", table_name="monitoring_alerts")
    op.drop_index("ix_mon_alerts_deploy_status", table_name="monitoring_alerts")
    op.drop_index("ix_monitoring_alerts_release_id", table_name="monitoring_alerts")
    op.drop_index("ix_monitoring_alerts_environment", table_name="monitoring_alerts")
    op.drop_table("monitoring_alerts")

    op.drop_index("ix_perf_eval_deploy_at", table_name="performance_evaluations")
    op.drop_index("ix_performance_evaluations_status", table_name="performance_evaluations")
    op.drop_index("ix_performance_evaluations_release_id", table_name="performance_evaluations")
    op.drop_table("performance_evaluations")

    op.drop_index("ix_gt_labels_deploy_rec_at", table_name="ground_truth_labels")
    op.drop_index("ix_ground_truth_labels_release_id", table_name="ground_truth_labels")
    op.drop_index("ix_ground_truth_labels_prediction_id", table_name="ground_truth_labels")
    op.drop_table("ground_truth_labels")

    op.drop_index("ix_drift_deploy_scope_eval", table_name="drift_evaluations")
    op.drop_index("ix_drift_evaluations_status", table_name="drift_evaluations")
    op.drop_index("ix_drift_evaluations_release_id", table_name="drift_evaluations")
    op.drop_table("drift_evaluations")

    op.drop_index("ix_mon_snapshots_env_captured", table_name="monitoring_snapshots")
    op.drop_index("ix_mon_snapshots_deploy_captured", table_name="monitoring_snapshots")
    op.drop_index("ix_monitoring_snapshots_release_id", table_name="monitoring_snapshots")
    op.drop_table("monitoring_snapshots")

    op.drop_index("ix_prediction_outcomes_deployment_id", table_name="prediction_outcomes")
    op.drop_table("prediction_outcomes")
