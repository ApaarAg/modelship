"""SQLAlchemy repository for lightweight async Control Plane job status."""

import uuid
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from modelship.control_plane.db import ControlPlaneJobORM
from modelship.control_plane.repositories.helpers import to_utc_iso, utc_now
from modelship.exceptions import ConflictError, PersistenceError


def _row_to_job(row: ControlPlaneJobORM) -> dict[str, Any]:
    return {
        "job_id": row.job_id,
        "job_type": row.job_type,
        "resource_id": row.resource_id,
        "status": row.status,
        "actor_id": row.actor_id,
        "result_payload": row.result_payload,
        "error_message": row.error_message,
        "created_at": to_utc_iso(row.created_at) or "",
        "started_at": to_utc_iso(row.started_at),
        "completed_at": to_utc_iso(row.completed_at),
    }


class JobRepository:
    """Repository tracking QUEUED / RUNNING / SUCCEEDED / FAILED background tasks."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def create_job(
        self,
        *,
        job_type: str,
        resource_id: str,
        actor_id: str,
        reject_if_active: bool = False,
    ) -> dict[str, Any]:
        now = utc_now()
        jid = f"job_{uuid.uuid4().hex[:14]}"
        try:
            with self._session_factory() as session, session.begin():
                if reject_if_active:
                    existing = session.scalars(
                        select(ControlPlaneJobORM).where(
                            ControlPlaneJobORM.job_type == job_type,
                            ControlPlaneJobORM.resource_id == resource_id,
                            ControlPlaneJobORM.status.in_(("QUEUED", "RUNNING")),
                        )
                    ).first()
                    if existing is not None:
                        raise ConflictError(
                            f"A '{job_type}' job is already active for '{resource_id}' "
                            f"(job_id={existing.job_id}).",
                            details={"job_id": existing.job_id, "resource_id": resource_id},
                        )
                row = ControlPlaneJobORM(
                    job_id=jid,
                    job_type=job_type,
                    resource_id=resource_id,
                    status="QUEUED",
                    actor_id=actor_id,
                    result_payload=None,
                    error_message=None,
                    created_at=now,
                    started_at=None,
                    completed_at=None,
                )
                session.add(row)
                session.flush()
                return _row_to_job(row)
        except ConflictError:
            raise
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed creating job for '{resource_id}'.") from exc

    def fail_orphaned_jobs(
        self,
        *,
        reason: str = "Aborted due to Control Plane restart before completion.",
    ) -> int:
        """Mark leftover QUEUED/RUNNING jobs from a prior process lifecycle as FAILED."""
        now = utc_now()
        try:
            with self._session_factory() as session, session.begin():
                result = session.execute(
                    update(ControlPlaneJobORM)
                    .where(ControlPlaneJobORM.status.in_(("QUEUED", "RUNNING")))
                    .values(
                        status="FAILED",
                        error_message=reason[:2000],
                        completed_at=now,
                    )
                )
                return int(result.rowcount or 0)
        except SQLAlchemyError as exc:
            raise PersistenceError("Failed recovering orphaned background jobs.") from exc

    def mark_running(self, job_id: str) -> dict[str, Any] | None:
        now = utc_now()
        try:
            with self._session_factory() as session, session.begin():
                row = session.get(ControlPlaneJobORM, job_id)
                if row is None:
                    return None
                row.status = "RUNNING"
                row.started_at = now
                session.flush()
                return _row_to_job(row)
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed marking job '{job_id}' RUNNING.") from exc

    def mark_finished(
        self,
        job_id: str,
        *,
        succeeded: bool,
        result_payload: dict[str, Any] | None = None,
        error_message: str | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now()
        try:
            with self._session_factory() as session, session.begin():
                row = session.get(ControlPlaneJobORM, job_id)
                if row is None:
                    return None
                row.status = "SUCCEEDED" if succeeded else "FAILED"
                row.result_payload = result_payload
                row.error_message = error_message[:2000] if error_message else None
                row.completed_at = now
                session.flush()
                return _row_to_job(row)
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed completing job '{job_id}'.") from exc

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        try:
            with self._session_factory() as session:
                row = session.get(ControlPlaneJobORM, job_id)
                return _row_to_job(row) if row is not None else None
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed loading job '{job_id}'.") from exc

    def list_jobs(
        self,
        *,
        resource_id: str | None = None,
        status: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        try:
            with self._session_factory() as session:
                stmt = select(ControlPlaneJobORM)
                if resource_id is not None:
                    stmt = stmt.where(ControlPlaneJobORM.resource_id == resource_id)
                if status is not None:
                    stmt = stmt.where(ControlPlaneJobORM.status == status)
                stmt = stmt.order_by(ControlPlaneJobORM.created_at.desc()).limit(limit)
                return [_row_to_job(r) for r in session.scalars(stmt).all()]
        except SQLAlchemyError as exc:
            raise PersistenceError("Failed listing background jobs.") from exc
