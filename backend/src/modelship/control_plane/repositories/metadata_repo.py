"""SQLAlchemy repository indexing Control Plane models, runs, candidates, releases, exports."""

from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from modelship.control_plane.db import (
    ControlPlaneCandidateORM,
    ControlPlaneExperimentRunORM,
    ControlPlaneExportORM,
    ControlPlaneModelORM,
    ControlPlanePackageORM,
    ControlPlanePromotionORM,
    ControlPlaneReleaseORM,
)
from modelship.control_plane.repositories.helpers import (
    execute_paginated_select,
    parse_utc_dt,
    to_utc_iso,
    utc_now,
)
from modelship.exceptions import ConflictError, PersistenceError


def _row_to_model(row: ControlPlaneModelORM) -> dict[str, Any]:
    return {
        "model_id": row.model_id,
        "name": row.name,
        "framework": row.framework,
        "task": row.task,
        "latest_version": row.latest_version,
        "description": row.description,
        "created_at": to_utc_iso(row.created_at) or "",
        "updated_at": to_utc_iso(row.updated_at) or "",
    }


def _row_to_run(row: ControlPlaneExperimentRunORM) -> dict[str, Any]:
    return {
        "run_id": row.run_id,
        "experiment_name": row.experiment_name,
        "model_id": row.model_id,
        "architecture": row.architecture,
        "status": row.status,
        "mlflow_run_id": row.mlflow_run_id,
        "checkpoint_sha256": row.checkpoint_sha256,
        "artifact_uri": row.artifact_uri,
        "hyperparameters": dict(row.hyperparameters_json),
        "metrics": dict(row.metrics_json),
        "duration_seconds": row.duration_seconds,
        "created_at": to_utc_iso(row.created_at) or "",
    }


def _row_to_candidate(row: ControlPlaneCandidateORM) -> dict[str, Any]:
    return {
        "candidate_id": row.candidate_id,
        "model_id": row.model_id,
        "run_id": row.run_id,
        "model_version": row.model_version,
        "architecture": row.architecture,
        "framework": row.framework,
        "checkpoint_sha256": row.checkpoint_sha256,
        "manifest_sha256": row.manifest_sha256,
        "artifact_uri": row.artifact_uri,
        "verification_passed": row.verification_passed,
        "gate_decision": row.gate_decision,
        "verification_payload": row.verification_payload,
        "gate_report_payload": row.gate_report_payload,
        "model_metadata_payload": dict(row.model_metadata_payload),
        "created_at": to_utc_iso(row.created_at) or "",
        "updated_at": to_utc_iso(row.updated_at) or "",
    }


def _row_to_release(row: ControlPlaneReleaseORM) -> dict[str, Any]:
    return {
        "release_id": row.release_id,
        "candidate_id": row.candidate_id,
        "model_id": row.model_id,
        "release_version": row.release_version,
        "status": row.status,
        "receipt_sha256": row.receipt_sha256,
        "artifact_sha256": row.artifact_sha256,
        "previous_release_id": row.previous_release_id,
        "signed_key_id": row.signed_key_id,
        "signature_status": row.signature_status,
        "artifact_uri": row.artifact_uri,
        "receipt_payload": dict(row.receipt_payload),
        "created_by": row.created_by,
        "revoked_reason": row.revoked_reason,
        "created_at": to_utc_iso(row.created_at) or "",
        "updated_at": to_utc_iso(row.updated_at) or "",
    }


def _row_to_promotion(row: ControlPlanePromotionORM) -> dict[str, Any]:
    return {
        "promotion_id": row.promotion_id,
        "release_id": row.release_id,
        "target_environment": row.target_environment,
        "decision": row.decision,
        "reason": row.reason,
        "requested_by": row.requested_by,
        "approved_by": row.approved_by,
        "executed_by": row.executed_by,
        "authorization_sha256": row.authorization_sha256,
        "payload": dict(row.payload),
        "authorized_at": to_utc_iso(row.authorized_at) or "",
    }


def _row_to_export(row: ControlPlaneExportORM) -> dict[str, Any]:
    return {
        "export_id": row.export_id,
        "release_id": row.release_id,
        "exported_format": row.exported_format,
        "exported_sha256": row.exported_sha256,
        "validation_status": row.validation_status,
        "max_abs_error": row.max_abs_error,
        "artifact_uri": row.artifact_uri,
        "record_payload": dict(row.record_payload),
        "exported_at": to_utc_iso(row.exported_at) or "",
    }


def _row_to_package(row: ControlPlanePackageORM) -> dict[str, Any]:
    return {
        "package_id": row.package_id,
        "release_id": row.release_id,
        "export_id": row.export_id,
        "promotion_id": row.promotion_id,
        "environment": row.environment,
        "model_sha256": row.model_sha256,
        "manifest_sha256": row.manifest_sha256,
        "artifact_uri": row.artifact_uri,
        "manifest_payload": dict(row.manifest_payload),
        "created_at": to_utc_iso(row.created_at) or "",
    }


class ControlPlaneMetadataRepository:
    """Repository persisting and querying indexed Control Plane lifecycle metadata."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def upsert_model(
        self,
        *,
        model_id: str,
        name: str,
        framework: str,
        task: str,
        latest_version: str,
        description: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        try:
            with self._session_factory() as session, session.begin():
                row = session.get(ControlPlaneModelORM, model_id)
                if row is None:
                    row = session.scalars(
                        select(ControlPlaneModelORM).where(ControlPlaneModelORM.name == name)
                    ).first()
                if row is not None:
                    row.framework = framework
                    row.task = task
                    row.latest_version = latest_version
                    if description is not None:
                        row.description = description
                    row.updated_at = now
                else:
                    row = ControlPlaneModelORM(
                        model_id=model_id,
                        name=name,
                        framework=framework,
                        task=task,
                        latest_version=latest_version,
                        description=description,
                        created_at=now,
                        updated_at=now,
                    )
                    session.add(row)
                session.flush()
                return _row_to_model(row)
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed persisting model '{name}'.") from exc

    def list_models(
        self,
        *,
        task: str | None = None,
        framework: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        try:
            with self._session_factory() as session:
                stmt = select(ControlPlaneModelORM)
                if task is not None:
                    stmt = stmt.where(ControlPlaneModelORM.task == task)
                if framework is not None:
                    stmt = stmt.where(ControlPlaneModelORM.framework == framework)
                stmt = stmt.order_by(ControlPlaneModelORM.updated_at.desc())
                rows, total = execute_paginated_select(session, stmt, limit=limit, offset=offset)
                return [_row_to_model(r) for r in rows], total
        except SQLAlchemyError as exc:
            raise PersistenceError("Failed listing Control Plane models.") from exc

    def get_model(self, model_id: str) -> dict[str, Any] | None:
        try:
            with self._session_factory() as session:
                row = session.get(ControlPlaneModelORM, model_id)
                if row is None:
                    row = session.scalars(
                        select(ControlPlaneModelORM).where(ControlPlaneModelORM.name == model_id)
                    ).first()
                return _row_to_model(row) if row is not None else None
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed loading model '{model_id}'.") from exc

    def upsert_run(
        self,
        *,
        run_id: str,
        experiment_name: str,
        model_id: str,
        architecture: str,
        status: str,
        artifact_uri: str,
        hyperparameters: dict[str, Any],
        metrics: dict[str, Any],
        mlflow_run_id: str | None = None,
        checkpoint_sha256: str | None = None,
        duration_seconds: float | None = None,
        created_at: datetime | str | None = None,
    ) -> dict[str, Any]:
        ts = parse_utc_dt(created_at) if created_at is not None else utc_now()
        try:
            with self._session_factory() as session, session.begin():
                row = session.get(ControlPlaneExperimentRunORM, run_id)
                if row is not None:
                    row.experiment_name = experiment_name
                    row.status = status
                    row.mlflow_run_id = mlflow_run_id or row.mlflow_run_id
                    row.checkpoint_sha256 = checkpoint_sha256 or row.checkpoint_sha256
                    row.metrics_json = dict(metrics)
                    row.duration_seconds = duration_seconds
                else:
                    row = ControlPlaneExperimentRunORM(
                        run_id=run_id,
                        experiment_name=experiment_name,
                        model_id=model_id,
                        architecture=architecture,
                        status=status,
                        mlflow_run_id=mlflow_run_id,
                        checkpoint_sha256=checkpoint_sha256,
                        artifact_uri=artifact_uri,
                        hyperparameters_json=dict(hyperparameters),
                        metrics_json=dict(metrics),
                        duration_seconds=duration_seconds,
                        created_at=ts,
                    )
                    session.add(row)
                session.flush()
                return _row_to_run(row)
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed persisting run '{run_id}'.") from exc

    def list_runs(
        self,
        *,
        experiment_name: str | None = None,
        architecture: str | None = None,
        status: str | None = None,
        model_id: str | None = None,
        sort_order: str = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        try:
            with self._session_factory() as session:
                stmt = select(ControlPlaneExperimentRunORM)
                if experiment_name is not None:
                    stmt = stmt.where(
                        ControlPlaneExperimentRunORM.experiment_name == experiment_name
                    )
                if architecture is not None:
                    stmt = stmt.where(ControlPlaneExperimentRunORM.architecture == architecture)
                if status is not None:
                    stmt = stmt.where(ControlPlaneExperimentRunORM.status == status)
                if model_id is not None:
                    stmt = stmt.where(ControlPlaneExperimentRunORM.model_id == model_id)
                order_col = (
                    ControlPlaneExperimentRunORM.created_at.asc()
                    if sort_order == "asc"
                    else ControlPlaneExperimentRunORM.created_at.desc()
                )
                stmt = stmt.order_by(order_col, ControlPlaneExperimentRunORM.run_id.asc())
                rows, total = execute_paginated_select(session, stmt, limit=limit, offset=offset)
                return [_row_to_run(r) for r in rows], total
        except SQLAlchemyError as exc:
            raise PersistenceError("Failed listing experiment runs.") from exc

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        try:
            with self._session_factory() as session:
                row = session.get(ControlPlaneExperimentRunORM, run_id)
                return _row_to_run(row) if row is not None else None
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed loading run '{run_id}'.") from exc

    def list_experiments_summary(
        self,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        try:
            with self._session_factory() as session:
                sub = (
                    select(
                        ControlPlaneExperimentRunORM.experiment_name.label("experiment_id"),
                        func.count(ControlPlaneExperimentRunORM.run_id).label("run_count"),
                        func.max(ControlPlaneExperimentRunORM.created_at).label("latest_run_at"),
                    )
                    .group_by(ControlPlaneExperimentRunORM.experiment_name)
                    .order_by(func.max(ControlPlaneExperimentRunORM.created_at).desc())
                )
                all_rows = session.execute(sub).all()
                total = len(all_rows)
                page = [
                    {
                        "experiment_id": r.experiment_id,
                        "name": r.experiment_id,
                        "run_count": int(r.run_count),
                        "latest_run_at": to_utc_iso(r.latest_run_at),
                    }
                    for r in all_rows[offset : offset + limit]
                ]
                return page, total
        except SQLAlchemyError as exc:
            raise PersistenceError("Failed summarizing experiments.") from exc

    def upsert_candidate(
        self,
        *,
        candidate_id: str,
        model_id: str,
        run_id: str | None,
        model_version: str,
        architecture: str,
        framework: str,
        checkpoint_sha256: str,
        manifest_sha256: str,
        artifact_uri: str,
        verification_passed: bool | None,
        gate_decision: str,
        model_metadata_payload: dict[str, Any],
        verification_payload: dict[str, Any] | None = None,
        gate_report_payload: dict[str, Any] | None = None,
        created_at: datetime | str | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        created_dt = parse_utc_dt(created_at) if created_at is not None else now
        try:
            with self._session_factory() as session, session.begin():
                row = session.get(ControlPlaneCandidateORM, candidate_id)
                if row is not None:
                    row.verification_passed = verification_passed
                    row.gate_decision = gate_decision
                    row.verification_payload = verification_payload
                    row.gate_report_payload = gate_report_payload
                    row.updated_at = now
                else:
                    row = ControlPlaneCandidateORM(
                        candidate_id=candidate_id,
                        model_id=model_id,
                        run_id=run_id,
                        model_version=model_version,
                        architecture=architecture,
                        framework=framework,
                        checkpoint_sha256=checkpoint_sha256,
                        manifest_sha256=manifest_sha256,
                        artifact_uri=artifact_uri,
                        verification_passed=verification_passed,
                        gate_decision=gate_decision,
                        verification_payload=verification_payload,
                        gate_report_payload=gate_report_payload,
                        model_metadata_payload=dict(model_metadata_payload),
                        created_at=created_dt,
                        updated_at=now,
                    )
                    session.add(row)
                session.flush()
                return _row_to_candidate(row)
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed persisting candidate '{candidate_id}'.") from exc

    def list_candidates(
        self,
        *,
        model_id: str | None = None,
        gate_decision: str | None = None,
        sort_order: str = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        try:
            with self._session_factory() as session:
                stmt = select(ControlPlaneCandidateORM)
                if model_id is not None:
                    stmt = stmt.where(ControlPlaneCandidateORM.model_id == model_id)
                if gate_decision is not None:
                    stmt = stmt.where(ControlPlaneCandidateORM.gate_decision == gate_decision)
                order_col = (
                    ControlPlaneCandidateORM.created_at.asc()
                    if sort_order == "asc"
                    else ControlPlaneCandidateORM.created_at.desc()
                )
                stmt = stmt.order_by(order_col, ControlPlaneCandidateORM.candidate_id.asc())
                rows, total = execute_paginated_select(session, stmt, limit=limit, offset=offset)
                return [_row_to_candidate(r) for r in rows], total
        except SQLAlchemyError as exc:
            raise PersistenceError("Failed listing candidates.") from exc

    def get_candidate(self, candidate_id: str) -> dict[str, Any] | None:
        try:
            with self._session_factory() as session:
                row = session.get(ControlPlaneCandidateORM, candidate_id)
                return _row_to_candidate(row) if row is not None else None
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed loading candidate '{candidate_id}'.") from exc

    def upsert_release(
        self,
        *,
        release_id: str,
        candidate_id: str,
        model_id: str,
        release_version: str,
        status: str,
        receipt_sha256: str,
        artifact_sha256: str,
        artifact_uri: str,
        receipt_payload: dict[str, Any],
        previous_release_id: str | None = None,
        signed_key_id: str | None = None,
        signature_status: str | None = None,
        created_by: str | None = None,
        revoked_reason: str | None = None,
        created_at: datetime | str | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        created_dt = parse_utc_dt(created_at) if created_at is not None else now
        try:
            with self._session_factory() as session, session.begin():
                row = session.get(ControlPlaneReleaseORM, release_id)
                if row is not None:
                    row.status = status
                    if signed_key_id is not None:
                        row.signed_key_id = signed_key_id
                    if signature_status is not None:
                        row.signature_status = signature_status
                    if revoked_reason is not None:
                        row.revoked_reason = revoked_reason
                    row.updated_at = now
                else:
                    row = ControlPlaneReleaseORM(
                        release_id=release_id,
                        candidate_id=candidate_id,
                        model_id=model_id,
                        release_version=release_version,
                        status=status,
                        receipt_sha256=receipt_sha256,
                        artifact_sha256=artifact_sha256,
                        previous_release_id=previous_release_id,
                        signed_key_id=signed_key_id,
                        signature_status=signature_status,
                        artifact_uri=artifact_uri,
                        receipt_payload=dict(receipt_payload),
                        created_by=created_by,
                        revoked_reason=revoked_reason,
                        created_at=created_dt,
                        updated_at=now,
                    )
                    session.add(row)
                session.flush()
                return _row_to_release(row)
        except IntegrityError as exc:
            raise ConflictError(
                f"Release '{release_id}' or version '{release_version}' conflicts with existing.",
                details={"release_id": release_id},
            ) from exc
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed persisting release '{release_id}'.") from exc

    def list_releases(
        self,
        *,
        status: str | None = None,
        model_id: str | None = None,
        sort_order: str = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        try:
            with self._session_factory() as session:
                stmt = select(ControlPlaneReleaseORM)
                if status is not None:
                    stmt = stmt.where(ControlPlaneReleaseORM.status == status)
                if model_id is not None:
                    stmt = stmt.where(ControlPlaneReleaseORM.model_id == model_id)
                order_col = (
                    ControlPlaneReleaseORM.created_at.asc()
                    if sort_order == "asc"
                    else ControlPlaneReleaseORM.created_at.desc()
                )
                stmt = stmt.order_by(order_col, ControlPlaneReleaseORM.release_id.asc())
                rows, total = execute_paginated_select(session, stmt, limit=limit, offset=offset)
                return [_row_to_release(r) for r in rows], total
        except SQLAlchemyError as exc:
            raise PersistenceError("Failed listing releases.") from exc

    def get_release(self, release_id: str) -> dict[str, Any] | None:
        try:
            with self._session_factory() as session:
                row = session.get(ControlPlaneReleaseORM, release_id)
                return _row_to_release(row) if row is not None else None
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed loading release '{release_id}'.") from exc

    def _upsert_promotion_in_session(
        self,
        session: Session,
        *,
        promotion_id: str,
        release_id: str,
        target_environment: str,
        decision: str,
        reason: str,
        requested_by: str,
        approved_by: str,
        executed_by: str,
        authorization_sha256: str,
        payload: dict[str, Any],
        authorized_at: datetime | str,
    ) -> dict[str, Any]:
        row = session.get(ControlPlanePromotionORM, promotion_id)
        if row is None:
            row = ControlPlanePromotionORM(
                promotion_id=promotion_id,
                release_id=release_id,
                target_environment=target_environment,
                decision=decision,
                reason=reason,
                requested_by=requested_by,
                approved_by=approved_by,
                executed_by=executed_by,
                authorization_sha256=authorization_sha256,
                payload=dict(payload),
                authorized_at=parse_utc_dt(authorized_at),
            )
            session.add(row)
            session.flush()
        return _row_to_promotion(row)

    def upsert_promotion(
        self,
        *,
        promotion_id: str,
        release_id: str,
        target_environment: str,
        decision: str,
        reason: str,
        requested_by: str,
        approved_by: str,
        executed_by: str,
        authorization_sha256: str,
        payload: dict[str, Any],
        authorized_at: datetime | str,
        session: Session | None = None,
    ) -> dict[str, Any]:
        kwargs = {
            "promotion_id": promotion_id,
            "release_id": release_id,
            "target_environment": target_environment,
            "decision": decision,
            "reason": reason,
            "requested_by": requested_by,
            "approved_by": approved_by,
            "executed_by": executed_by,
            "authorization_sha256": authorization_sha256,
            "payload": payload,
            "authorized_at": authorized_at,
        }
        try:
            if session is not None:
                return self._upsert_promotion_in_session(session, **kwargs)
            with self._session_factory() as own_session, own_session.begin():
                return self._upsert_promotion_in_session(own_session, **kwargs)
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed persisting promotion '{promotion_id}'.") from exc

    def list_promotions(
        self,
        *,
        release_id: str | None = None,
        environment: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        try:
            with self._session_factory() as session:
                stmt = select(ControlPlanePromotionORM)
                if release_id is not None:
                    stmt = stmt.where(ControlPlanePromotionORM.release_id == release_id)
                if environment is not None:
                    stmt = stmt.where(ControlPlanePromotionORM.target_environment == environment)
                stmt = stmt.order_by(ControlPlanePromotionORM.authorized_at.desc())
                rows, total = execute_paginated_select(session, stmt, limit=limit, offset=offset)
                return [_row_to_promotion(r) for r in rows], total
        except SQLAlchemyError as exc:
            raise PersistenceError("Failed listing promotions.") from exc

    def get_promotion(self, promotion_id: str) -> dict[str, Any] | None:
        try:
            with self._session_factory() as session:
                row = session.get(ControlPlanePromotionORM, promotion_id)
                return _row_to_promotion(row) if row is not None else None
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed loading promotion '{promotion_id}'.") from exc

    def upsert_export(
        self,
        *,
        export_id: str,
        release_id: str,
        exported_format: str,
        exported_sha256: str,
        validation_status: str,
        max_abs_error: float | None,
        artifact_uri: str,
        record_payload: dict[str, Any],
        exported_at: datetime | str,
    ) -> dict[str, Any]:
        try:
            with self._session_factory() as session, session.begin():
                row = session.get(ControlPlaneExportORM, export_id)
                if row is None:
                    row = ControlPlaneExportORM(
                        export_id=export_id,
                        release_id=release_id,
                        exported_format=exported_format,
                        exported_sha256=exported_sha256,
                        validation_status=validation_status,
                        max_abs_error=max_abs_error,
                        artifact_uri=artifact_uri,
                        record_payload=dict(record_payload),
                        exported_at=parse_utc_dt(exported_at),
                    )
                    session.add(row)
                    session.flush()
                return _row_to_export(row)
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed persisting export '{export_id}'.") from exc

    def list_exports(
        self,
        *,
        release_id: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        try:
            with self._session_factory() as session:
                stmt = select(ControlPlaneExportORM)
                if release_id is not None:
                    stmt = stmt.where(ControlPlaneExportORM.release_id == release_id)
                stmt = stmt.order_by(ControlPlaneExportORM.exported_at.desc())
                rows, total = execute_paginated_select(session, stmt, limit=limit, offset=offset)
                return [_row_to_export(r) for r in rows], total
        except SQLAlchemyError as exc:
            raise PersistenceError("Failed listing exports.") from exc

    def upsert_package(
        self,
        *,
        package_id: str,
        release_id: str,
        export_id: str,
        promotion_id: str,
        environment: str,
        model_sha256: str,
        manifest_sha256: str,
        artifact_uri: str,
        manifest_payload: dict[str, Any],
        created_at: datetime | str,
    ) -> dict[str, Any]:
        try:
            with self._session_factory() as session, session.begin():
                row = session.get(ControlPlanePackageORM, package_id)
                if row is None:
                    row = ControlPlanePackageORM(
                        package_id=package_id,
                        release_id=release_id,
                        export_id=export_id,
                        promotion_id=promotion_id,
                        environment=environment,
                        model_sha256=model_sha256,
                        manifest_sha256=manifest_sha256,
                        artifact_uri=artifact_uri,
                        manifest_payload=dict(manifest_payload),
                        created_at=parse_utc_dt(created_at),
                    )
                    session.add(row)
                    session.flush()
                return _row_to_package(row)
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed persisting deployment package '{package_id}'.") from exc

    def list_packages(
        self,
        *,
        release_id: str | None = None,
        environment: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        try:
            with self._session_factory() as session:
                stmt = select(ControlPlanePackageORM)
                if release_id is not None:
                    stmt = stmt.where(ControlPlanePackageORM.release_id == release_id)
                if environment is not None:
                    stmt = stmt.where(ControlPlanePackageORM.environment == environment)
                stmt = stmt.order_by(ControlPlanePackageORM.created_at.desc())
                rows, total = execute_paginated_select(session, stmt, limit=limit, offset=offset)
                return [_row_to_package(r) for r in rows], total
        except SQLAlchemyError as exc:
            raise PersistenceError("Failed listing deployment packages.") from exc
