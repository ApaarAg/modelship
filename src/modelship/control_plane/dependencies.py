"""Dependency injection and application-scoped state for the Control Plane."""

import os
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from fastapi import Depends, Request
from sqlalchemy import Engine, inspect
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from modelship.config import load_config
from modelship.control_plane.config import ControlPlaneSettings
from modelship.control_plane.security.rate_limit import SlidingWindowRateLimiter
from modelship.deploy.db import create_db_engine
from modelship.exceptions import PersistenceError


class ControlPlaneState:
    """Thread-safe shared Control Plane state created during FastAPI lifespan."""

    def __init__(self, settings: ControlPlaneSettings) -> None:
        self.settings = settings
        self.base_config = load_config()
        self.work_dir: Path = settings.work_dir or self.base_config.work_dir
        self.artifacts_dir: Path = settings.artifacts_dir or self.base_config.artifacts_dir
        self.data_dir: Path = settings.data_dir or self.base_config.data_dir
        self.keys_dir: Path = settings.keys_dir or (self.work_dir / "keys")
        self.trust_policy_path: Path = settings.trust_policy_path or (
            self.work_dir / "trust" / "trust_policy.json"
        )
        self.mlflow_tracking_uri: str = (
            settings.mlflow_tracking_uri or self.base_config.resolved_mlflow_tracking_uri
        )
        self.database_url: str | None = self._resolve_database_url(settings)
        self.engine: Engine | None = None
        self.session_factory: sessionmaker[Session] | None = None
        self._runtime_jwt_secret: str = self._init_jwt_secret(settings)
        self.rate_limiter = SlidingWindowRateLimiter()
        self.job_executor: ThreadPoolExecutor | None = None
        self.rollback_lock = threading.Lock()
        self.runtime_controller: Any | None = None

    @staticmethod
    def _resolve_database_url(settings: ControlPlaneSettings) -> str | None:
        if settings.database_url:
            return settings.database_url
        for env_key in ("MODELSHIP_SERVE_DATABASE_URL", "DATABASE_URL"):
            raw = os.environ.get(env_key, "").strip()
            if raw:
                return raw
        return None

    @staticmethod
    def _init_jwt_secret(settings: ControlPlaneSettings) -> str:
        explicit = settings.resolve_jwt_secret(allow_dev_ephemeral=True)
        if explicit:
            return explicit
        # Ephemeral development/test secret generated per Control Plane instance
        return secrets.token_urlsafe(48)

    @property
    def jwt_secret(self) -> str:
        return self._runtime_jwt_secret

    def startup(self) -> None:
        """Initialize DB session factory, recover interrupted jobs, and start job pool."""
        if self.database_url:
            self.engine = create_db_engine(self.database_url)
            self.session_factory = sessionmaker(bind=self.engine, expire_on_commit=False)
            try:
                if inspect(self.engine).has_table("cp_background_jobs"):
                    from modelship.control_plane.repositories.job_repo import JobRepository

                    JobRepository(self.session_factory).fail_orphaned_jobs()
            except SQLAlchemyError:
                pass
        if self.job_executor is None:
            self.job_executor = ThreadPoolExecutor(
                max_workers=self.settings.job_max_workers,
                thread_name_prefix="modelship-cp-job",
            )

    def shutdown(self) -> None:
        """Dispose DB connections and wait for background workers on shutdown."""
        if self.job_executor is not None:
            self.job_executor.shutdown(wait=True)
            self.job_executor = None
        if self.engine is not None:
            self.engine.dispose()
            self.engine = None
            self.session_factory = None

    def check_readiness(self) -> tuple[bool, bool, bool, str]:
        """Return ``(database_configured, database_healthy, schema_ready, detail)``."""
        if not self.database_url or self.engine is None:
            return False, False, False, "Control-plane database URL is not configured."

        try:
            with self.engine.connect() as conn:
                conn.exec_driver_sql("SELECT 1")
        except SQLAlchemyError as exc:
            return True, False, False, f"Database unreachable: {type(exc).__name__}"

        try:
            tables = set(inspect(self.engine).get_table_names())
        except SQLAlchemyError as exc:
            return True, True, False, f"Database schema check failed: {type(exc).__name__}"

        required = {"deployments", "predictions", "cp_users", "cp_audit_logs", "cp_releases"}
        if not required.issubset(tables):
            missing = sorted(required - tables)
            return (
                True,
                True,
                False,
                "Control-plane schema incomplete; run Alembic migrations "
                f"(missing={','.join(missing[:4])}).",
            )
        return True, True, True, "Ready"


def get_cp_state(request: Request) -> ControlPlaneState:
    """FastAPI dependency returning the app's ``ControlPlaneState``."""
    return request.app.state.cp_state


def require_session_factory(state: ControlPlaneState) -> sessionmaker[Session]:
    """Return initialized SQLAlchemy ``sessionmaker`` or raise ``PersistenceError``."""
    if state.session_factory is None:
        raise PersistenceError("Control Plane database is not initialized.")
    return state.session_factory


def enforce_auth_rate_limit(
    request: Request,
    state: ControlPlaneState = Depends(get_cp_state),  # noqa: B008
) -> None:
    """Apply configured sliding-window rate limits to authentication endpoints."""
    client_host = request.client.host if request.client is not None else "unknown"
    state.rate_limiter.check(
        f"auth:{client_host}:{request.url.path}",
        limit=state.settings.auth_rate_limit_requests,
        window_seconds=state.settings.auth_rate_limit_window_seconds,
    )


def enforce_write_rate_limit(
    request: Request,
    state: ControlPlaneState = Depends(get_cp_state),  # noqa: B008
) -> None:
    """Apply configured sliding-window rate limits to sensitive Control Plane mutations."""
    client_host = request.client.host if request.client is not None else "unknown"
    state.rate_limiter.check(
        f"write:{client_host}",
        limit=state.settings.write_rate_limit_requests,
        window_seconds=state.settings.write_rate_limit_window_seconds,
    )
