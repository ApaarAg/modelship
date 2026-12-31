"""SQLAlchemy 2.x ORM models and database helpers for deployment and prediction records."""

import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    Engine,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    create_engine,
    event,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Declarative base for ModelShip deployment database tables."""


_JSON_VARIANT = JSON().with_variant(JSONB(), "postgresql")


class DeploymentORM(Base):
    """Durable operational deployment record per execution attempt."""

    __tablename__ = "deployments"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING', 'DEPLOYING', 'ACTIVE', 'FAILED', 'SUPERSEDED')",
            name="ck_deployments_status",
        ),
        Index("ix_deployments_env_status", "environment", "status"),
        Index(
            "uq_deployments_env_active",
            "environment",
            unique=True,
            sqlite_where=text("status = 'ACTIVE'"),
            postgresql_where=text("status = 'ACTIVE'"),
        ),
    )

    deployment_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    release_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    export_id: Mapped[str] = mapped_column(String(128), nullable=False)
    promotion_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    environment: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    package_digest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    runtime_backend: Mapped[str] = mapped_column(String(64), nullable=False)
    runtime_version: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    previous_deployment_id: Mapped[str | None] = mapped_column(
        String(128),
        ForeignKey("deployments.deployment_id", ondelete="SET NULL"),
        nullable=True,
    )
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text(), nullable=True)
    deployment_metadata: Mapped[dict[str, Any]] = mapped_column(_JSON_VARIANT, nullable=False)


class PredictionORM(Base):
    """Durable inference telemetry record without raw tensor input/output persistence."""

    __tablename__ = "predictions"
    __table_args__ = (
        CheckConstraint("status IN ('SUCCESS', 'ERROR')", name="ck_predictions_status"),
        CheckConstraint("latency_ms >= 0.0", name="ck_predictions_latency_nonneg"),
        CheckConstraint("batch_size >= 1", name="ck_predictions_batch_ge_one"),
        Index("ix_predictions_deploy_req_at", "deployment_id", "requested_at"),
    )

    prediction_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    deployment_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("deployments.deployment_id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    release_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    model_version: Mapped[str] = mapped_column(String(64), nullable=False)
    request_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), index=True, nullable=False
    )
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    latency_ms: Mapped[float] = mapped_column(Float(), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    batch_size: Mapped[int] = mapped_column(Integer(), nullable=False)
    error_category: Mapped[str | None] = mapped_column(String(128), nullable=True)


def create_db_engine(
    database_url: str,
    *,
    connect_timeout_seconds: int = 2,
    statement_timeout_ms: int = 3000,
) -> Engine:
    """Create a configured SQLAlchemy 2.x engine for PostgreSQL (or SQLite tests)."""
    connect_args: dict[str, Any] = {}
    engine_kwargs: dict[str, Any] = {"pool_pre_ping": True}

    if database_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
    else:
        connect_args["connect_timeout"] = connect_timeout_seconds
        connect_args["options"] = (
            f"-c statement_timeout={statement_timeout_ms} -c lock_timeout=2000"
        )
        if sys.platform.startswith("linux"):
            connect_args["tcp_user_timeout"] = connect_timeout_seconds * 1000
        engine_kwargs["pool_timeout"] = float(connect_timeout_seconds)

    engine = create_engine(database_url, connect_args=connect_args, **engine_kwargs)

    if database_url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


def run_migrations(
    database_url: str,
    *,
    alembic_ini_path: Path | str | None = None,
    revision: str = "head",
) -> None:
    """Apply Alembic database migrations explicitly up to ``revision``."""
    from alembic import command
    from alembic.config import Config

    if alembic_ini_path is not None:
        ini = Path(alembic_ini_path)
    else:
        # Resolve repo-root alembic.ini or working-directory alembic.ini
        pkg_root_candidate = Path(__file__).resolve().parents[3] / "alembic.ini"
        cwd_candidate = Path.cwd() / "alembic.ini"
        ini = pkg_root_candidate if pkg_root_candidate.is_file() else cwd_candidate

    cfg = Config(str(ini))
    cfg.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(cfg, revision)
