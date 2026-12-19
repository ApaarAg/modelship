"""SQLAlchemy 2.x ORM models for ModelShip Control Plane metadata, RBAC, jobs, and audit logs."""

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

CONTROL_PLANE_TABLE_NAMES: frozenset[str] = frozenset(
    {
        "cp_users",
        "cp_refresh_sessions",
        "cp_models",
        "cp_experiment_runs",
        "cp_candidates",
        "cp_releases",
        "cp_promotions",
        "cp_exports",
        "cp_deployment_packages",
        "cp_rollback_records",
        "cp_background_jobs",
        "cp_audit_logs",
        "cp_approval_requests",
    }
)


class ControlPlaneUserORM(Base):
    """Control-plane user account with salted scrypt password hash and RBAC role."""

    __tablename__ = "cp_users"
    __table_args__ = (
        CheckConstraint("role IN ('viewer', 'operator', 'approver')", name="ck_cp_users_role"),
    )

    user_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    username: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    email: Mapped[str | None] = mapped_column(String(256), unique=True, nullable=True)
    password_hash: Mapped[str] = mapped_column(Text(), nullable=False)
    role: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ControlPlaneRefreshSessionORM(Base):
    """Revocable hashed refresh-token session tied to a Control Plane user."""

    __tablename__ = "cp_refresh_sessions"
    __table_args__ = (Index("ix_cp_refresh_user_revoked", "user_id", "revoked_at"),)

    session_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("cp_users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    user_agent: Mapped[str | None] = mapped_column(String(256), nullable=True)
    ip_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)


class ControlPlaneModelORM(Base):
    """Logical model family metadata indexed for dashboard querying."""

    __tablename__ = "cp_models"

    model_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    name: Mapped[str] = mapped_column(String(256), unique=True, index=True, nullable=False)
    framework: Mapped[str] = mapped_column(String(64), nullable=False)
    task: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    latest_version: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str | None] = mapped_column(Text(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ControlPlaneExperimentRunORM(Base):
    """Indexed training/experiment run metadata referencing filesystem/MLflow runs."""

    __tablename__ = "cp_experiment_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('COMPLETED', 'FAILED', 'RUNNING')",
            name="ck_cp_runs_status",
        ),
        Index("ix_cp_runs_exp_created", "experiment_name", "created_at"),
    )

    run_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    experiment_name: Mapped[str] = mapped_column(String(256), index=True, nullable=False)
    model_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("cp_models.model_id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    architecture: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    mlflow_run_id: Mapped[str | None] = mapped_column(String(128), index=True, nullable=True)
    checkpoint_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    artifact_uri: Mapped[str] = mapped_column(String(512), nullable=False)
    hyperparameters_json: Mapped[dict[str, Any]] = mapped_column(_JSON_VARIANT, nullable=False)
    metrics_json: Mapped[dict[str, Any]] = mapped_column(_JSON_VARIANT, nullable=False)
    duration_seconds: Mapped[float | None] = mapped_column(Float(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ControlPlaneCandidateORM(Base):
    """Indexed release candidate metadata, integrity status, and gate outcome."""

    __tablename__ = "cp_candidates"
    __table_args__ = (
        CheckConstraint(
            "gate_decision IN ('PENDING', 'PASS', 'FAIL', 'INCOMPLETE')",
            name="ck_cp_candidates_gate_decision",
        ),
        Index("ix_cp_candidates_model_created", "model_id", "created_at"),
    )

    candidate_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    model_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("cp_models.model_id", ondelete="RESTRICT"),
        nullable=False,
    )
    run_id: Mapped[str | None] = mapped_column(
        String(128),
        ForeignKey("cp_experiment_runs.run_id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    model_version: Mapped[str] = mapped_column(String(64), nullable=False)
    architecture: Mapped[str] = mapped_column(String(128), nullable=False)
    framework: Mapped[str] = mapped_column(String(64), nullable=False)
    checkpoint_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    manifest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    artifact_uri: Mapped[str] = mapped_column(String(512), nullable=False)
    verification_passed: Mapped[bool | None] = mapped_column(Boolean(), nullable=True)
    gate_decision: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    verification_payload: Mapped[dict[str, Any] | None] = mapped_column(
        _JSON_VARIANT, nullable=True
    )
    gate_report_payload: Mapped[dict[str, Any] | None] = mapped_column(_JSON_VARIANT, nullable=True)
    model_metadata_payload: Mapped[dict[str, Any]] = mapped_column(_JSON_VARIANT, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ControlPlaneReleaseORM(Base):
    """Indexed release metadata mirroring immutable canonical receipt digests and status."""

    __tablename__ = "cp_releases"
    __table_args__ = (
        CheckConstraint(
            "status IN ('CREATED', 'VERIFIED', 'ACTIVE', 'SUPERSEDED', 'REVOKED')",
            name="ck_cp_releases_status",
        ),
        UniqueConstraint("model_id", "release_version", name="uq_cp_releases_model_version"),
        Index("ix_cp_releases_status_created", "status", "created_at"),
    )

    release_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    candidate_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("cp_candidates.candidate_id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    model_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("cp_models.model_id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    release_version: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    receipt_sha256: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    artifact_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    previous_release_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    signed_key_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    signature_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    artifact_uri: Mapped[str] = mapped_column(String(512), nullable=False)
    receipt_payload: Mapped[dict[str, Any]] = mapped_column(_JSON_VARIANT, nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    revoked_reason: Mapped[str | None] = mapped_column(Text(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ControlPlanePromotionORM(Base):
    """Promotion authorization records linked to verified releases."""

    __tablename__ = "cp_promotions"
    __table_args__ = (
        CheckConstraint("decision IN ('APPROVED', 'REJECTED')", name="ck_cp_promotions_decision"),
        Index("ix_cp_promotions_rel_env", "release_id", "target_environment"),
    )

    promotion_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    release_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("cp_releases.release_id", ondelete="RESTRICT"),
        nullable=False,
    )
    target_environment: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(Text(), nullable=False)
    requested_by: Mapped[str] = mapped_column(String(128), nullable=False)
    approved_by: Mapped[str] = mapped_column(String(128), nullable=False)
    executed_by: Mapped[str] = mapped_column(String(128), nullable=False)
    authorization_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(_JSON_VARIANT, nullable=False)
    authorized_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ControlPlaneExportORM(Base):
    """Exported ONNX artifact metadata and parity validation summary."""

    __tablename__ = "cp_exports"
    __table_args__ = (
        CheckConstraint("validation_status IN ('VALID', 'INVALID')", name="ck_cp_exports_status"),
    )

    export_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    release_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("cp_releases.release_id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    exported_format: Mapped[str] = mapped_column(String(32), nullable=False)
    exported_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    validation_status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    max_abs_error: Mapped[float | None] = mapped_column(Float(), nullable=True)
    artifact_uri: Mapped[str] = mapped_column(String(512), nullable=False)
    record_payload: Mapped[dict[str, Any]] = mapped_column(_JSON_VARIANT, nullable=False)
    exported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ControlPlanePackageORM(Base):
    """Self-contained deployment package metadata referencing release, export, and promotion."""

    __tablename__ = "cp_deployment_packages"
    __table_args__ = (Index("ix_cp_packages_env_created", "environment", "created_at"),)

    package_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    release_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("cp_releases.release_id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    export_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("cp_exports.export_id", ondelete="RESTRICT"),
        nullable=False,
    )
    promotion_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("cp_promotions.promotion_id", ondelete="RESTRICT"),
        nullable=False,
    )
    environment: Mapped[str] = mapped_column(String(64), nullable=False)
    model_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    manifest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    artifact_uri: Mapped[str] = mapped_column(String(512), nullable=False)
    manifest_payload: Mapped[dict[str, Any]] = mapped_column(_JSON_VARIANT, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ControlPlaneRollbackORM(Base):
    """Rollback authorizations, concurrency guard, and execution audit records."""

    __tablename__ = "cp_rollback_records"
    __table_args__ = (
        CheckConstraint(
            "auth_status IN ('APPROVED', 'REVOKED', 'CONSUMED')",
            name="ck_cp_rollback_auth_status",
        ),
        CheckConstraint(
            "execution_status IN ('NOT_EXECUTED', 'IN_PROGRESS', 'SUCCEEDED', 'FAILED')",
            name="ck_cp_rollback_exec_status",
        ),
        Index("ix_cp_rollback_env_auth_at", "target_environment", "authorized_at"),
        Index(
            "uq_cp_rollback_env_in_progress",
            "target_environment",
            unique=True,
            sqlite_where=text("execution_status = 'IN_PROGRESS'"),
            postgresql_where=text("execution_status = 'IN_PROGRESS'"),
        ),
    )

    rollback_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    target_environment: Mapped[str] = mapped_column(String(64), nullable=False)
    current_active_release_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    target_release_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("cp_releases.release_id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    previous_deployment_id: Mapped[str | None] = mapped_column(
        String(128),
        ForeignKey("deployments.deployment_id", ondelete="SET NULL"),
        nullable=True,
    )
    executed_deployment_id: Mapped[str | None] = mapped_column(
        String(128),
        ForeignKey("deployments.deployment_id", ondelete="SET NULL"),
        nullable=True,
    )
    auth_status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    execution_status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    requested_by: Mapped[str] = mapped_column(String(128), nullable=False)
    approved_by: Mapped[str] = mapped_column(String(128), nullable=False)
    executed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reason: Mapped[str] = mapped_column(Text(), nullable=False)
    authorization_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text(), nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(_JSON_VARIANT, nullable=False)
    authorized_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ControlPlaneJobORM(Base):
    """Durable PostgreSQL-backed job queue with leases, retries, and idempotency."""

    __tablename__ = "cp_background_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED')",
            name="ck_cp_jobs_status",
        ),
        CheckConstraint("attempt_count >= 0", name="ck_cp_jobs_attempt_nonneg"),
        CheckConstraint("max_attempts >= 1", name="ck_cp_jobs_max_attempts_pos"),
        Index("ix_cp_jobs_resource_status", "resource_id", "status"),
        Index("ix_cp_jobs_claimable", "status", "scheduled_at"),
        Index("ix_cp_jobs_lease_expires", "status", "lease_expires_at"),
        Index(
            "uq_cp_jobs_idempotency_key",
            "idempotency_key",
            unique=True,
            sqlite_where=text("idempotency_key IS NOT NULL"),
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
    )

    job_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    job_type: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    resource_id: Mapped[str] = mapped_column(String(128), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(_JSON_VARIANT, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    result_payload: Mapped[dict[str, Any] | None] = mapped_column(_JSON_VARIANT, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text(), nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer(), nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer(), nullable=False, default=3)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    worker_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)


class ControlPlaneAuditLogORM(Base):
    """Append-only durable audit record for authentication and privileged actions."""

    __tablename__ = "cp_audit_logs"
    __table_args__ = (
        CheckConstraint(
            "outcome IN ('SUCCESS', 'DENIED', 'FAILED')",
            name="ck_cp_audit_outcome",
        ),
        Index("ix_cp_audit_action_at", "action", "occurred_at"),
        Index("ix_cp_audit_actor_at", "actor_id", "occurred_at"),
    )

    event_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    actor_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    action: Mapped[str] = mapped_column(String(128), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    resource_id: Mapped[str | None] = mapped_column(String(128), index=True, nullable=True)
    outcome: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text(), nullable=True)
    request_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    details_json: Mapped[dict[str, Any]] = mapped_column(_JSON_VARIANT, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), index=True, nullable=False
    )


class ControlPlaneApprovalRequestORM(Base):
    """Server-side approval request binding authenticated requester identity for SoD."""

    __tablename__ = "cp_approval_requests"
    __table_args__ = (
        CheckConstraint(
            "action_type IN ('PROMOTION', 'ROLLBACK')",
            name="ck_cp_approval_action_type",
        ),
        CheckConstraint(
            "status IN ('PENDING', 'CONSUMED', 'REVOKED')",
            name="ck_cp_approval_status",
        ),
        Index("ix_cp_approval_target_status", "target_release_id", "target_environment", "status"),
    )

    request_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    action_type: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    target_release_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("cp_releases.release_id", ondelete="RESTRICT"),
        nullable=False,
    )
    target_environment: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    requested_by_user_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    requested_by_username: Mapped[str] = mapped_column(String(128), nullable=False)
    reason: Mapped[str] = mapped_column(Text(), nullable=False)
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    consumed_resource_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), index=True, nullable=False
    )
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ControlPlaneRateLimitEventORM(Base):
    """Shared sliding-window rate-limit event log for multi-replica enforcement."""

    __tablename__ = "cp_rate_limit_events"
    __table_args__ = (Index("ix_cp_rate_limit_bucket_created", "bucket_key", "created_at"),)

    event_id: Mapped[int] = mapped_column(
        Integer().with_variant(BigInteger(), "postgresql"),
        primary_key=True,
        autoincrement=True,
    )
    bucket_key: Mapped[str] = mapped_column(String(256), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ControlPlaneJobMetricCounterORM(Base):
    """Shared monotonic counters for durable job events across multiple workers."""

    __tablename__ = "cp_job_metric_counters"

    metric_name: Mapped[str] = mapped_column(String(128), primary_key=True)
    label_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[int] = mapped_column(
        Integer().with_variant(BigInteger(), "postgresql"),
        nullable=False,
        default=0,
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
