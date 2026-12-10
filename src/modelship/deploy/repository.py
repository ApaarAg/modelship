"""Transactional SQLAlchemy repositories for deployment and prediction records."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from modelship.deploy.db import DeploymentORM, PredictionORM, create_db_engine
from modelship.deploy.models import DeploymentManifest, DeploymentRecord, PredictionRecord
from modelship.exceptions import ConflictError, PersistenceError
from modelship.monitor.db import PredictionOutcomeORM


def _to_utc_iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC).isoformat()
    return dt.astimezone(UTC).isoformat()


def _row_to_deployment(row: DeploymentORM) -> DeploymentRecord:
    return DeploymentRecord(
        deployment_id=row.deployment_id,
        release_id=row.release_id,
        export_id=row.export_id,
        promotion_id=row.promotion_id,
        environment=row.environment,
        package_digest_sha256=row.package_digest_sha256,
        runtime_backend=row.runtime_backend,
        runtime_version=row.runtime_version,
        status=row.status,  # type: ignore[arg-type]
        previous_deployment_id=row.previous_deployment_id,
        started_at=_to_utc_iso(row.started_at) or "",
        completed_at=_to_utc_iso(row.completed_at),
        failure_reason=row.failure_reason,
        deployment_metadata=dict(row.deployment_metadata),
    )


def _row_to_prediction(row: PredictionORM) -> PredictionRecord:
    return PredictionRecord(
        prediction_id=row.prediction_id,
        deployment_id=row.deployment_id,
        release_id=row.release_id,
        model_version=row.model_version,
        request_id=row.request_id,
        requested_at=_to_utc_iso(row.requested_at) or "",
        completed_at=_to_utc_iso(row.completed_at) or "",
        latency_ms=float(row.latency_ms),
        status=row.status,  # type: ignore[arg-type]
        batch_size=int(row.batch_size),
        error_category=row.error_category,
    )


class DeploymentRepository:
    """Repository managing durable ``deployments`` state transitions."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def create_deployment(
        self,
        *,
        deployment_id: str,
        release_id: str,
        export_id: str,
        promotion_id: str,
        environment: str,
        package_digest_sha256: str,
        runtime_backend: str,
        runtime_version: str,
        status: str = "PENDING",
        deployment_metadata: dict[str, Any] | None = None,
    ) -> DeploymentRecord:
        now = datetime.now(tz=UTC)
        try:
            with self._session_factory() as session, session.begin():
                existing = session.get(DeploymentORM, deployment_id)
                if existing is not None:
                    existing.status = status
                    existing.runtime_backend = runtime_backend
                    existing.runtime_version = runtime_version
                    existing.package_digest_sha256 = package_digest_sha256
                    if deployment_metadata:
                        existing.deployment_metadata = {
                            **(existing.deployment_metadata or {}),
                            **deployment_metadata,
                        }
                    session.flush()
                    return _row_to_deployment(existing)

                row = DeploymentORM(
                    deployment_id=deployment_id,
                    release_id=release_id,
                    export_id=export_id,
                    promotion_id=promotion_id,
                    environment=environment,
                    package_digest_sha256=package_digest_sha256,
                    runtime_backend=runtime_backend,
                    runtime_version=runtime_version,
                    status=status,
                    previous_deployment_id=None,
                    started_at=now,
                    completed_at=None,
                    failure_reason=None,
                    deployment_metadata=deployment_metadata or {},
                )
                session.add(row)
                session.flush()
                return _row_to_deployment(row)
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed to persist deployment record '{deployment_id}': {type(exc).__name__}",
                details={"deployment_id": deployment_id},
            ) from exc

    def mark_deploying(self, deployment_id: str) -> DeploymentRecord:
        try:
            with self._session_factory() as session, session.begin():
                row = session.get(DeploymentORM, deployment_id)
                if row is None:
                    raise PersistenceError(f"Deployment not found: {deployment_id}")
                row.status = "DEPLOYING"
                session.flush()
                return _row_to_deployment(row)
        except PersistenceError:
            raise
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed updating deployment '{deployment_id}' to DEPLOYING: {type(exc).__name__}"
            ) from exc

    def mark_active(self, deployment_id: str) -> DeploymentRecord:
        now = datetime.now(tz=UTC)
        try:
            with self._session_factory() as session, session.begin():
                row = session.get(DeploymentORM, deployment_id)
                if row is None:
                    raise PersistenceError(f"Deployment not found: {deployment_id}")

                stmt = select(DeploymentORM).where(
                    DeploymentORM.environment == row.environment,
                    DeploymentORM.status == "ACTIVE",
                    DeploymentORM.deployment_id != deployment_id,
                )
                bind = session.get_bind()
                if bind is not None and bind.dialect.name != "sqlite":
                    stmt = stmt.with_for_update()
                prev_rows = session.scalars(stmt).all()
                prev_id: str | None = None
                for prev in prev_rows:
                    prev.status = "SUPERSEDED"
                    if prev.completed_at is None:
                        prev.completed_at = now
                    prev_id = prev.deployment_id
                # Flush SUPERSEDED before setting ACTIVE so partial unique index never trips.
                session.flush()

                row.previous_deployment_id = prev_id or row.previous_deployment_id
                row.status = "ACTIVE"
                row.completed_at = now
                row.failure_reason = None
                session.flush()
                return _row_to_deployment(row)
        except PersistenceError:
            raise
        except IntegrityError as exc:
            raise ConflictError(
                f"Concurrent activation conflict for deployment '{deployment_id}'.",
                details={"deployment_id": deployment_id},
            ) from exc
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed activating deployment '{deployment_id}': {type(exc).__name__}"
            ) from exc

    def mark_failed(self, deployment_id: str, reason: str) -> DeploymentRecord:
        now = datetime.now(tz=UTC)
        try:
            with self._session_factory() as session, session.begin():
                row = session.get(DeploymentORM, deployment_id)
                if row is None:
                    raise PersistenceError(f"Deployment not found: {deployment_id}")
                row.status = "FAILED"
                row.completed_at = now
                row.failure_reason = reason[:1000]
                session.flush()
                return _row_to_deployment(row)
        except PersistenceError:
            raise
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed marking deployment '{deployment_id}' FAILED: {type(exc).__name__}"
            ) from exc

    def get_deployment(self, deployment_id: str) -> DeploymentRecord | None:
        try:
            with self._session_factory() as session:
                row = session.get(DeploymentORM, deployment_id)
                return _row_to_deployment(row) if row is not None else None
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed loading deployment '{deployment_id}'.") from exc

    def list_deployments(self, *, environment: str | None = None) -> list[DeploymentRecord]:
        try:
            with self._session_factory() as session:
                stmt = select(DeploymentORM).order_by(DeploymentORM.started_at.desc())
                if environment is not None:
                    stmt = stmt.where(DeploymentORM.environment == environment)
                rows = session.scalars(stmt).all()
                return [_row_to_deployment(r) for r in rows]
        except SQLAlchemyError as exc:
            raise PersistenceError("Failed listing deployments.") from exc

    def get_active_deployment(self, environment: str) -> DeploymentRecord | None:
        try:
            with self._session_factory() as session:
                stmt = (
                    select(DeploymentORM)
                    .where(
                        DeploymentORM.environment == environment,
                        DeploymentORM.status == "ACTIVE",
                    )
                    .order_by(DeploymentORM.started_at.desc())
                )
                row = session.scalars(stmt).first()
                return _row_to_deployment(row) if row is not None else None
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed querying active deployment for '{environment}'."
            ) from exc


class PredictionRepository:
    """Repository persisting parameterized prediction audit records."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory
        self._has_outcomes_table: bool | None = None

    def _outcomes_table_ready(self, session: Session) -> bool:
        if self._has_outcomes_table is None:
            bind = session.get_bind()
            self._has_outcomes_table = inspect(bind).has_table("prediction_outcomes")
        return self._has_outcomes_table

    def record_prediction(
        self,
        *,
        prediction_id: str,
        deployment_id: str,
        release_id: str,
        model_version: str,
        request_id: str,
        requested_at: datetime,
        completed_at: datetime,
        latency_ms: float,
        status: str,
        batch_size: int,
        error_category: str | None = None,
        predicted_outcomes: list[Any] | None = None,
    ) -> PredictionRecord:
        try:
            with self._session_factory() as session, session.begin():
                row = PredictionORM(
                    prediction_id=prediction_id,
                    deployment_id=deployment_id,
                    release_id=release_id,
                    model_version=model_version,
                    request_id=request_id,
                    requested_at=requested_at,
                    completed_at=completed_at,
                    latency_ms=latency_ms,
                    status=status,
                    batch_size=batch_size,
                    error_category=error_category,
                )
                session.add(row)
                if predicted_outcomes and self._outcomes_table_ready(session):
                    for item in predicted_outcomes:
                        sample_idx = (
                            item.sample_index
                            if hasattr(item, "sample_index")
                            else int(item["sample_index"])
                        )
                        task = item.task if hasattr(item, "task") else str(item["task"])
                        pred_val = (
                            item.predicted_value
                            if hasattr(item, "predicted_value")
                            else item["predicted_value"]
                        )
                        conf = (
                            item.confidence
                            if hasattr(item, "confidence")
                            else item.get("confidence")
                        )
                        session.add(
                            PredictionOutcomeORM(
                                prediction_id=prediction_id,
                                sample_index=sample_idx,
                                deployment_id=deployment_id,
                                task=task,
                                predicted_value=pred_val,
                                confidence=conf,
                                recorded_at=completed_at,
                            )
                        )
                session.flush()
                return _row_to_prediction(row)
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed to persist prediction record: {type(exc).__name__}",
                details={"request_id": request_id},
            ) from exc

    def list_predictions(
        self,
        deployment_id: str,
        *,
        limit: int = 100,
    ) -> list[PredictionRecord]:
        try:
            with self._session_factory() as session:
                stmt = (
                    select(PredictionORM)
                    .where(PredictionORM.deployment_id == deployment_id)
                    .order_by(PredictionORM.requested_at.desc())
                    .limit(limit)
                )
                rows = session.scalars(stmt).all()
                return [_row_to_prediction(r) for r in rows]
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed listing predictions for deployment '{deployment_id}'."
            ) from exc


class SQLAlchemyPersistenceAdapter:
    """Adapter bridging ``InferenceService`` to SQLAlchemy repositories."""

    def __init__(self, database_url: str) -> None:
        self.engine = create_db_engine(database_url)
        self.session_factory = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.deployments = DeploymentRepository(self.session_factory)
        self.predictions = PredictionRepository(self.session_factory)

    def ping(self) -> bool:
        try:
            with self.engine.connect() as conn:
                conn.exec_driver_sql("SELECT 1")
            return True
        except SQLAlchemyError:
            return False

    def start_deployment(
        self,
        *,
        deployment_id: str,
        manifest: DeploymentManifest,
        package_digest_sha256: str,
        runtime_backend: str,
        runtime_version: str,
    ) -> None:
        self.deployments.create_deployment(
            deployment_id=deployment_id,
            release_id=manifest.release_id,
            export_id=manifest.export_id,
            promotion_id=manifest.promotion_id,
            environment=manifest.environment,
            package_digest_sha256=package_digest_sha256,
            runtime_backend=runtime_backend,
            runtime_version=runtime_version,
            status="DEPLOYING",
            deployment_metadata={
                "package_id": manifest.package_id,
                "release_version": manifest.release_version,
                "model_name": manifest.model_metadata.name,
                "task": manifest.model_metadata.task,
                "class_labels": [
                    label
                    for label, _ in sorted(manifest.class_to_idx.items(), key=lambda kv: kv[1])
                ]
                if manifest.class_to_idx
                else None,
            },
        )

    def mark_deployment_active(self, deployment_id: str) -> None:
        self.deployments.mark_active(deployment_id)

    def mark_deployment_failed(self, deployment_id: str, reason: str) -> None:
        self.deployments.mark_failed(deployment_id, reason)

    def record_prediction(
        self,
        *,
        prediction_id: str,
        deployment_id: str,
        release_id: str,
        model_version: str,
        request_id: str,
        requested_at: datetime,
        completed_at: datetime,
        latency_ms: float,
        status: str,
        batch_size: int,
        error_category: str | None = None,
        predicted_outcomes: list[Any] | None = None,
    ) -> None:
        self.predictions.record_prediction(
            prediction_id=prediction_id,
            deployment_id=deployment_id,
            release_id=release_id,
            model_version=model_version,
            request_id=request_id,
            requested_at=requested_at,
            completed_at=completed_at,
            latency_ms=latency_ms,
            status=status,
            batch_size=batch_size,
            error_category=error_category,
            predicted_outcomes=predicted_outcomes,
        )

    def close(self) -> None:
        self.engine.dispose()
