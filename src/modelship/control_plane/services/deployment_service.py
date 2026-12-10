"""Deployment runtime lifecycle and prediction metadata service."""

import contextlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy import desc, select
from sqlalchemy.orm import Session, sessionmaker

from modelship.control_plane.pagination import (
    PaginatedResponse,
    PaginationParams,
    build_paginated_response,
    paginate_sequence,
)
from modelship.control_plane.repositories.helpers import to_utc_iso
from modelship.control_plane.schemas.deployments import CreateDeploymentRequest
from modelship.control_plane.services.artifact_store import (
    ArtifactStore,
    artifact_uri,
    validate_safe_id,
)
from modelship.control_plane.services.audit_service import AuditService
from modelship.deploy.db import DeploymentORM, PredictionORM
from modelship.deploy.manager import deploy_start, stop_local_deployment
from modelship.deploy.models import DeploymentRecord, PersistenceMode
from modelship.deploy.package import verify_deployment_package
from modelship.deploy.repository import DeploymentRepository
from modelship.exceptions import ControlPlaneError, ReleaseError, ResourceNotFoundError
from modelship.receipts.authorization import reconcile_environment_state
from modelship.receipts.lifecycle import load_release
from modelship.receipts.models import TrustPolicy
from modelship.receipts.signing import load_trust_policy


class RuntimeController(Protocol):
    """Abstraction over serving runtime startup and shutdown for clean testability."""

    def start(
        self,
        *,
        package_dir: Path,
        environment: str,
        deployment_id: str | None,
        database_url: str,
        mode: str,
        host: str,
        port: int,
        persistence_mode: PersistenceMode,
        keys_dir: Path,
        trust_policy: TrustPolicy,
        trust_policy_path: Path | None = None,
        require_signature: bool = False,
    ) -> DeploymentRecord: ...

    def stop(self, deployment_id: str) -> dict[str, Any]: ...


class LocalRuntimeController:
    """Default runtime controller delegating to ModelShip's local/Docker deploy engine."""

    def start(
        self,
        *,
        package_dir: Path,
        environment: str,
        deployment_id: str | None,
        database_url: str,
        mode: str,
        host: str,
        port: int,
        persistence_mode: PersistenceMode,
        keys_dir: Path,
        trust_policy: TrustPolicy,
        trust_policy_path: Path | None = None,
        require_signature: bool = False,
    ) -> DeploymentRecord:
        return deploy_start(
            package_dir,
            environment=environment,
            mode=mode,  # type: ignore[arg-type]
            database_url=database_url,
            host=host,
            port=port,
            persistence_mode=persistence_mode,
            keys_dir=keys_dir,
            trust_policy_path=trust_policy_path,
            trust_policy=trust_policy,
            require_signature=require_signature,
            deployment_id=deployment_id,
        )

    def stop(self, deployment_id: str) -> dict[str, Any]:
        return stop_local_deployment(deployment_id)


def _sanitize_deployment_dict(record: DeploymentRecord) -> dict[str, Any]:
    raw = record.model_dump(mode="json")
    meta = dict(raw.get("deployment_metadata") or {})
    pkg_id = meta.get("package_id")
    meta.pop("package_dir", None)
    if pkg_id and "artifact_uri" not in meta:
        meta["artifact_uri"] = artifact_uri("deployments", str(pkg_id))
    raw["deployment_metadata"] = meta
    return raw


def _row_to_prediction_dict(row: PredictionORM) -> dict[str, Any]:
    return {
        "prediction_id": row.prediction_id,
        "deployment_id": row.deployment_id,
        "release_id": row.release_id,
        "model_version": row.model_version,
        "request_id": row.request_id,
        "requested_at": to_utc_iso(row.requested_at) or "",
        "completed_at": to_utc_iso(row.completed_at) or "",
        "latency_ms": float(row.latency_ms),
        "status": row.status,
        "batch_size": int(row.batch_size),
        "error_category": row.error_category,
    }


class DeploymentService:
    """Orchestrates verified package deployments and read-only prediction telemetry queries."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        database_url: str,
        artifact_store: ArtifactStore,
        audit_service: AuditService,
        keys_dir: Path,
        trust_policy_path: Path,
        runtime_controller: RuntimeController | None = None,
    ) -> None:
        self._sf = session_factory
        self._db_url = database_url
        self._store = artifact_store
        self._audit = audit_service
        self._keys_dir = Path(keys_dir)
        self._trust_policy_path = Path(trust_policy_path)
        self._runtime: RuntimeController = runtime_controller or LocalRuntimeController()
        self._deploy_repo = DeploymentRepository(session_factory)

    def _active_trust_policy(self) -> TrustPolicy:
        return load_trust_policy(trust_policy_path=self._trust_policy_path)

    def list_deployments(
        self,
        *,
        environment: str | None = None,
        status: str | None = None,
        release_id: str | None = None,
        pagination: PaginationParams,
    ) -> PaginatedResponse[dict[str, Any]]:
        rows = self._deploy_repo.list_deployments(environment=environment)
        if status is not None:
            rows = [r for r in rows if r.status == status]
        if release_id is not None:
            rows = [r for r in rows if r.release_id == release_id]
        if pagination.sort_order == "asc":
            rows.sort(key=lambda r: (r.started_at, r.deployment_id))
        else:
            rows.sort(key=lambda r: (r.started_at, r.deployment_id), reverse=True)
        items = [_sanitize_deployment_dict(r) for r in rows]
        return paginate_sequence(items, limit=pagination.limit, offset=pagination.offset)

    def get_active_deployment(self, *, environment: str = "staging") -> dict[str, Any]:
        safe_env = validate_safe_id(environment, label="environment")
        rec = self._deploy_repo.get_active_deployment(safe_env)
        if rec is None:
            raise ResourceNotFoundError(
                f"No ACTIVE deployment found for environment '{safe_env}'.",
                details={"environment": safe_env},
            )
        return _sanitize_deployment_dict(rec)

    def get_deployment(self, deployment_id: str) -> dict[str, Any]:
        safe_id = validate_safe_id(deployment_id, label="deployment_id")
        rec = self._deploy_repo.get_deployment(safe_id)
        if rec is None:
            raise ResourceNotFoundError(
                f"Deployment '{safe_id}' was not found.",
                details={"deployment_id": safe_id},
            )
        return _sanitize_deployment_dict(rec)

    def create_deployment(
        self,
        payload: CreateDeploymentRequest,
        *,
        actor_id: str,
        actor_role: str,
        request_id: str,
    ) -> dict[str, Any]:
        pkg_dir = self._store.resolve_package_dir(payload.package_id)
        policy = self._active_trust_policy()
        manifest = verify_deployment_package(
            pkg_dir,
            keys_dir=self._keys_dir,
            trust_policy=policy,
        )
        rel_record = load_release(manifest.release_id, output_dir=self._store.releases_root)
        if rel_record.status == "REVOKED":
            raise ReleaseError(
                f"Cannot deploy revoked release '{manifest.release_id}'.",
                details={"release_id": manifest.release_id},
            )
        safe_dep_id = (
            validate_safe_id(payload.deployment_id, label="deployment_id")
            if payload.deployment_id is not None
            else None
        )
        if safe_dep_id and self._deploy_repo.get_deployment(safe_dep_id) is not None:
            raise ControlPlaneError(
                f"Deployment '{safe_dep_id}' already exists.",
                details={"deployment_id": safe_dep_id},
            )

        rec = self._runtime.start(
            package_dir=pkg_dir,
            environment=payload.environment,
            deployment_id=safe_dep_id,
            database_url=self._db_url,
            mode=payload.mode,
            host=payload.host,
            port=payload.port,
            persistence_mode=payload.persistence_mode,
            keys_dir=self._keys_dir,
            trust_policy=policy,
            trust_policy_path=self._trust_policy_path,
            require_signature=policy.require_signature,
        )
        with contextlib.suppress(Exception):
            reconcile_environment_state(
                environment=rec.environment,
                release_id=rec.release_id,
                promotion_id=rec.promotion_id,
                deployment_id=rec.deployment_id,
                output_dir=self._store.releases_root,
            )
            self._store.sync_releases()
        self._audit.record(
            actor_id=actor_id,
            actor_role=actor_role,
            action="deployment.create",
            resource_type="deployment",
            resource_id=rec.deployment_id,
            outcome="SUCCESS",
            request_id=request_id,
            details={
                "package_id": payload.package_id,
                "release_id": rec.release_id,
                "environment": rec.environment,
            },
        )
        return _sanitize_deployment_dict(rec)

    def stop_deployment(
        self,
        deployment_id: str,
        *,
        actor_id: str,
        actor_role: str,
        request_id: str,
    ) -> dict[str, Any]:
        safe_id = validate_safe_id(deployment_id, label="deployment_id")
        rec = self._deploy_repo.get_deployment(safe_id)
        if rec is None:
            raise ResourceNotFoundError(
                f"Deployment '{safe_id}' was not found.",
                details={"deployment_id": safe_id},
            )
        stopped = False
        mode: str | None = None
        with contextlib.suppress(Exception):
            res = self._runtime.stop(safe_id)
            stopped = bool(res.get("stopped", True))
            mode = res.get("mode")

        final_status = rec.status
        env_name = rec.environment
        if rec.status == "ACTIVE":
            now = datetime.now(tz=UTC)
            with self._sf() as session, session.begin():
                row = session.get(DeploymentORM, safe_id)
                if row is not None and row.status == "ACTIVE":
                    row.status = "SUPERSEDED"
                    row.completed_at = row.completed_at or now
                    final_status = "SUPERSEDED"
                    env_name = row.environment

        if self._deploy_repo.get_active_deployment(env_name) is None:
            with contextlib.suppress(Exception):
                reconcile_environment_state(
                    environment=env_name,
                    release_id=None,
                    promotion_id=None,
                    deployment_id=safe_id,
                    output_dir=self._store.releases_root,
                )
                self._store.sync_releases()

        self._audit.record(
            actor_id=actor_id,
            actor_role=actor_role,
            action="deployment.stop",
            resource_type="deployment",
            resource_id=safe_id,
            outcome="SUCCESS",
            request_id=request_id,
            details={"stopped_runtime": stopped, "final_status": final_status},
        )
        return {
            "deployment_id": safe_id,
            "stopped": stopped,
            "status": final_status,
            "mode": mode,
        }

    def list_predictions(
        self,
        *,
        deployment_id: str | None = None,
        release_id: str | None = None,
        status: str | None = None,
        pagination: PaginationParams,
    ) -> PaginatedResponse[dict[str, Any]]:
        from modelship.control_plane.repositories.helpers import execute_paginated_select

        with self._sf() as session:
            stmt = select(PredictionORM)
            if deployment_id is not None:
                stmt = stmt.where(PredictionORM.deployment_id == deployment_id)
            if release_id is not None:
                stmt = stmt.where(PredictionORM.release_id == release_id)
            if status is not None:
                stmt = stmt.where(PredictionORM.status == status)
            order_col = (
                PredictionORM.requested_at.asc()
                if pagination.sort_order == "asc"
                else desc(PredictionORM.requested_at)
            )
            stmt = stmt.order_by(order_col, PredictionORM.prediction_id.asc())
            rows, total = execute_paginated_select(
                session,
                stmt,
                limit=pagination.limit,
                offset=pagination.offset,
            )
            return build_paginated_response(
                items=[_row_to_prediction_dict(r) for r in rows],
                limit=pagination.limit,
                offset=pagination.offset,
                total=total,
            )

    def get_prediction(self, prediction_id: str) -> dict[str, Any]:
        safe_id = validate_safe_id(prediction_id, label="prediction_id")
        with self._sf() as session:
            row = session.get(PredictionORM, safe_id)
            if row is None:
                raise ResourceNotFoundError(
                    f"Prediction '{safe_id}' was not found.",
                    details={"prediction_id": safe_id},
                )
            return _row_to_prediction_dict(row)
