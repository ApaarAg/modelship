"""SQLAlchemy 2.x ORM models for Stage 3 monitoring persistence tables."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from modelship.deploy.db import _JSON_VARIANT, Base

MONITORING_TABLE_NAMES: frozenset[str] = frozenset(
    {
        "prediction_outcomes",
        "monitoring_snapshots",
        "drift_evaluations",
        "ground_truth_labels",
        "performance_evaluations",
        "monitoring_alerts",
    }
)


class PredictionOutcomeORM(Base):
    """Compact, privacy-safe predicted label/scalar outcomes keyed to ``predictions``."""

    __tablename__ = "prediction_outcomes"
    __table_args__ = (
        CheckConstraint("sample_index >= 0", name="ck_prediction_outcomes_idx_nonneg"),
        Index("ix_prediction_outcomes_deployment_id", "deployment_id"),
    )

    prediction_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("predictions.prediction_id", ondelete="CASCADE"),
        primary_key=True,
    )
    sample_index: Mapped[int] = mapped_column(Integer(), primary_key=True, default=0)
    deployment_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("deployments.deployment_id", ondelete="CASCADE"),
        nullable=False,
    )
    task: Mapped[str] = mapped_column(String(64), nullable=False)
    predicted_value: Mapped[Any] = mapped_column(_JSON_VARIANT, nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float(), nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class MonitoringSnapshotORM(Base):
    """Point-in-time metrics and privacy-safe feature/output summary snapshot."""

    __tablename__ = "monitoring_snapshots"
    __table_args__ = (
        CheckConstraint("total_requests >= 0", name="ck_mon_snapshots_total_req"),
        CheckConstraint("successful_predictions >= 0", name="ck_mon_snapshots_succ"),
        CheckConstraint("failed_predictions >= 0", name="ck_mon_snapshots_fail"),
        CheckConstraint("persistence_failures >= 0", name="ck_mon_snapshots_pers_fail"),
        Index("ix_mon_snapshots_deploy_captured", "deployment_id", "captured_at"),
        Index("ix_mon_snapshots_env_captured", "environment", "captured_at"),
    )

    snapshot_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    deployment_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("deployments.deployment_id", ondelete="CASCADE"),
        nullable=False,
    )
    release_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    environment: Mapped[str] = mapped_column(String(64), nullable=False)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    total_requests: Mapped[int] = mapped_column(BigInteger(), nullable=False)
    successful_predictions: Mapped[int] = mapped_column(BigInteger(), nullable=False)
    failed_predictions: Mapped[int] = mapped_column(BigInteger(), nullable=False)
    persistence_failures: Mapped[int] = mapped_column(BigInteger(), nullable=False)
    error_rate: Mapped[float] = mapped_column(Float(), nullable=False)
    throughput_rps: Mapped[float] = mapped_column(Float(), nullable=False)
    latency_p50_ms: Mapped[float | None] = mapped_column(Float(), nullable=True)
    latency_p95_ms: Mapped[float | None] = mapped_column(Float(), nullable=True)
    latency_p99_ms: Mapped[float | None] = mapped_column(Float(), nullable=True)
    deployment_available: Mapped[bool] = mapped_column(Boolean(), nullable=False)
    metrics_payload: Mapped[dict[str, Any]] = mapped_column(_JSON_VARIANT, nullable=False)
    input_summary: Mapped[dict[str, Any] | None] = mapped_column(_JSON_VARIANT, nullable=True)
    prediction_summary: Mapped[dict[str, Any] | None] = mapped_column(_JSON_VARIANT, nullable=True)


class DriftEvaluationORM(Base):
    """Persisted input or prediction distribution drift evaluation."""

    __tablename__ = "drift_evaluations"
    __table_args__ = (
        CheckConstraint("drift_scope IN ('INPUT', 'PREDICTION')", name="ck_drift_scope"),
        CheckConstraint(
            "status IN ('NORMAL', 'WARNING', 'CRITICAL', 'INSUFFICIENT_DATA', 'INVALID')",
            name="ck_drift_status",
        ),
        CheckConstraint("sample_count >= 0", name="ck_drift_sample_count"),
        UniqueConstraint("deployment_id", "idempotency_key", name="uq_drift_deploy_idemp"),
        Index("ix_drift_deploy_scope_eval", "deployment_id", "drift_scope", "evaluated_at"),
    )

    evaluation_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    deployment_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("deployments.deployment_id", ondelete="CASCADE"),
        nullable=False,
    )
    release_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    drift_scope: Mapped[str] = mapped_column(String(32), nullable=False)
    reference_id: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    sample_count: Mapped[int] = mapped_column(Integer(), nullable=False)
    reference_sample_count: Mapped[int] = mapped_column(Integer(), nullable=False)
    max_psi: Mapped[float | None] = mapped_column(Float(), nullable=True)
    min_p_value: Mapped[float | None] = mapped_column(Float(), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    result_payload: Mapped[dict[str, Any]] = mapped_column(_JSON_VARIANT, nullable=False)
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class GroundTruthLabelORM(Base):
    """Delayed ground-truth label record with DB-level duplicate protection."""

    __tablename__ = "ground_truth_labels"
    __table_args__ = (
        CheckConstraint("sample_index >= 0", name="ck_gt_labels_idx_nonneg"),
        UniqueConstraint("prediction_id", "sample_index", name="uq_gt_labels_pred_sample"),
        Index("ix_gt_labels_deploy_rec_at", "deployment_id", "recorded_at"),
    )

    label_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    prediction_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("predictions.prediction_id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    sample_index: Mapped[int] = mapped_column(Integer(), nullable=False, default=0)
    deployment_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("deployments.deployment_id", ondelete="CASCADE"),
        nullable=False,
    )
    release_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    task: Mapped[str] = mapped_column(String(64), nullable=False)
    true_label: Mapped[Any] = mapped_column(_JSON_VARIANT, nullable=False)
    label_source: Mapped[str] = mapped_column(String(64), nullable=False)
    label_metadata: Mapped[dict[str, Any]] = mapped_column(_JSON_VARIANT, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PerformanceEvaluationORM(Base):
    """Persisted delayed-label model performance evaluation record."""

    __tablename__ = "performance_evaluations"
    __table_args__ = (
        CheckConstraint(
            "status IN ('OK', 'INSUFFICIENT_DATA', 'INVALID')",
            name="ck_perf_eval_status",
        ),
        CheckConstraint("labeled_count >= 0", name="ck_perf_eval_labeled_nonneg"),
        Index("ix_perf_eval_deploy_at", "deployment_id", "evaluated_at"),
    )

    perf_eval_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    deployment_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("deployments.deployment_id", ondelete="CASCADE"),
        nullable=False,
    )
    release_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    task: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    labeled_count: Mapped[int] = mapped_column(Integer(), nullable=False)
    result_payload: Mapped[dict[str, Any]] = mapped_column(_JSON_VARIANT, nullable=False)
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class MonitoringAlertORM(Base):
    """Alert records enforcing at most one OPEN alert per ``(deployment_id, dedupe_key)``."""

    __tablename__ = "monitoring_alerts"
    __table_args__ = (
        CheckConstraint("severity IN ('WARNING', 'CRITICAL')", name="ck_mon_alerts_severity"),
        CheckConstraint("status IN ('OPEN', 'RESOLVED')", name="ck_mon_alerts_status"),
        CheckConstraint("occurrence_count >= 1", name="ck_mon_alerts_occ_ge_one"),
        Index("ix_mon_alerts_deploy_status", "deployment_id", "status", "last_seen_at"),
        Index(
            "uq_monitoring_alerts_open_dedupe",
            "deployment_id",
            "dedupe_key",
            unique=True,
            sqlite_where=text("status = 'OPEN'"),
            postgresql_where=text("status = 'OPEN'"),
        ),
    )

    alert_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    dedupe_key: Mapped[str] = mapped_column(String(256), nullable=False)
    deployment_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("deployments.deployment_id", ondelete="CASCADE"),
        nullable=False,
    )
    environment: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    release_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    rule_type: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    explanation: Mapped[str] = mapped_column(Text(), nullable=False)
    recommendation: Mapped[str] = mapped_column(Text(), nullable=False)
    metric_name: Mapped[str] = mapped_column(String(128), nullable=False)
    metric_value: Mapped[float | None] = mapped_column(Float(), nullable=True)
    threshold_value: Mapped[float | None] = mapped_column(Float(), nullable=True)
    context: Mapped[dict[str, Any]] = mapped_column(_JSON_VARIANT, nullable=False)
    triggered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    occurrence_count: Mapped[int] = mapped_column(Integer(), nullable=False, default=1)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text(), nullable=True)
