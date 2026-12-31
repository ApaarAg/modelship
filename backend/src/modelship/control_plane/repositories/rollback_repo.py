"""Transactional SQLAlchemy repository for rollback authorizations and executions."""

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from modelship.control_plane.db import ControlPlaneRollbackORM
from modelship.control_plane.repositories.helpers import (
    execute_paginated_select,
    parse_utc_dt,
    to_utc_iso,
    utc_now,
)
from modelship.exceptions import ConflictError, PersistenceError


def _row_to_rollback(row: ControlPlaneRollbackORM) -> dict[str, Any]:
    return {
        "rollback_id": row.rollback_id,
        "target_environment": row.target_environment,
        "current_active_release_id": row.current_active_release_id,
        "target_release_id": row.target_release_id,
        "previous_deployment_id": row.previous_deployment_id,
        "executed_deployment_id": row.executed_deployment_id,
        "auth_status": row.auth_status,
        "execution_status": row.execution_status,
        "requested_by": row.requested_by,
        "approved_by": row.approved_by,
        "executed_by": row.executed_by,
        "reason": row.reason,
        "authorization_sha256": row.authorization_sha256,
        "error_message": row.error_message,
        "payload": dict(row.payload),
        "authorized_at": to_utc_iso(row.authorized_at) or "",
        "executed_at": to_utc_iso(row.executed_at),
    }


class RollbackRepository:
    """Repository managing rollback records and single-in-flight environment locking."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def _create_authorization_in_session(
        self,
        session: Session,
        *,
        rollback_id: str,
        target_environment: str,
        current_active_release_id: str | None,
        target_release_id: str,
        requested_by: str,
        approved_by: str,
        reason: str,
        authorization_sha256: str,
        payload: dict[str, Any],
        authorized_at: datetime | str,
    ) -> dict[str, Any]:
        existing = session.get(ControlPlaneRollbackORM, rollback_id)
        if existing is not None:
            return _row_to_rollback(existing)
        row = ControlPlaneRollbackORM(
            rollback_id=rollback_id,
            target_environment=target_environment,
            current_active_release_id=current_active_release_id,
            target_release_id=target_release_id,
            previous_deployment_id=None,
            executed_deployment_id=None,
            auth_status="APPROVED",
            execution_status="NOT_EXECUTED",
            requested_by=requested_by,
            approved_by=approved_by,
            executed_by=None,
            reason=reason,
            authorization_sha256=authorization_sha256,
            error_message=None,
            payload=dict(payload),
            authorized_at=parse_utc_dt(authorized_at),
            executed_at=None,
        )
        session.add(row)
        session.flush()
        return _row_to_rollback(row)

    def create_authorization_record(
        self,
        *,
        rollback_id: str,
        target_environment: str,
        current_active_release_id: str | None,
        target_release_id: str,
        requested_by: str,
        approved_by: str,
        reason: str,
        authorization_sha256: str,
        payload: dict[str, Any],
        authorized_at: datetime | str,
        session: Session | None = None,
    ) -> dict[str, Any]:
        kwargs = {
            "rollback_id": rollback_id,
            "target_environment": target_environment,
            "current_active_release_id": current_active_release_id,
            "target_release_id": target_release_id,
            "requested_by": requested_by,
            "approved_by": approved_by,
            "reason": reason,
            "authorization_sha256": authorization_sha256,
            "payload": payload,
            "authorized_at": authorized_at,
        }
        try:
            if session is not None:
                return self._create_authorization_in_session(session, **kwargs)
            with self._session_factory() as own_session, own_session.begin():
                return self._create_authorization_in_session(own_session, **kwargs)
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed persisting rollback authorization '{rollback_id}'."
            ) from exc

    def claim_execution(self, rollback_id: str, *, executed_by: str) -> dict[str, Any] | None:
        """Atomically transition APPROVED rollback -> IN_PROGRESS under row & unique index lock."""
        try:
            with self._session_factory() as session, session.begin():
                row = session.scalars(
                    select(ControlPlaneRollbackORM)
                    .where(ControlPlaneRollbackORM.rollback_id == rollback_id)
                    .with_for_update()
                ).first()
                if row is None:
                    return None
                if row.auth_status == "REVOKED":
                    raise ConflictError(f"Rollback '{rollback_id}' has been revoked.")
                if row.auth_status == "CONSUMED" or row.execution_status == "SUCCEEDED":
                    raise ConflictError(f"Rollback '{rollback_id}' has already been executed.")
                if row.execution_status == "IN_PROGRESS":
                    raise ConflictError(f"Rollback '{rollback_id}' is already in progress.")

                row.execution_status = "IN_PROGRESS"
                row.executed_by = executed_by
                row.error_message = None
                session.flush()
                return _row_to_rollback(row)
        except IntegrityError as exc:
            raise ConflictError(
                "Another rollback execution is already in progress for this environment.",
                details={"rollback_id": rollback_id},
            ) from exc
        except ConflictError:
            raise
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed claiming rollback execution for '{rollback_id}'."
            ) from exc

    def complete_execution(
        self,
        rollback_id: str,
        *,
        succeeded: bool,
        previous_deployment_id: str | None = None,
        executed_deployment_id: str | None = None,
        error_message: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        try:
            with self._session_factory() as session, session.begin():
                row = session.scalars(
                    select(ControlPlaneRollbackORM)
                    .where(ControlPlaneRollbackORM.rollback_id == rollback_id)
                    .with_for_update()
                ).first()
                if row is None:
                    raise PersistenceError(f"Rollback record '{rollback_id}' not found.")
                if succeeded:
                    row.auth_status = "CONSUMED"
                    row.execution_status = "SUCCEEDED"
                    row.previous_deployment_id = previous_deployment_id
                    row.executed_deployment_id = executed_deployment_id
                    row.error_message = None
                else:
                    row.execution_status = "FAILED"
                    row.previous_deployment_id = previous_deployment_id
                    row.executed_deployment_id = executed_deployment_id
                    row.error_message = (error_message or "Rollback execution failed.")[:2000]
                row.executed_at = now
                session.flush()
                return _row_to_rollback(row)
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed finalizing rollback '{rollback_id}'.") from exc

    def get_rollback(self, rollback_id: str) -> dict[str, Any] | None:
        try:
            with self._session_factory() as session:
                row = session.get(ControlPlaneRollbackORM, rollback_id)
                return _row_to_rollback(row) if row is not None else None
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed loading rollback '{rollback_id}'.") from exc

    def list_rollbacks(
        self,
        *,
        environment: str | None = None,
        execution_status: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        try:
            with self._session_factory() as session:
                stmt = select(ControlPlaneRollbackORM)
                if environment is not None:
                    stmt = stmt.where(ControlPlaneRollbackORM.target_environment == environment)
                if execution_status is not None:
                    stmt = stmt.where(ControlPlaneRollbackORM.execution_status == execution_status)
                stmt = stmt.order_by(ControlPlaneRollbackORM.authorized_at.desc())
                rows, total = execute_paginated_select(session, stmt, limit=limit, offset=offset)
                return [_row_to_rollback(r) for r in rows], total
        except SQLAlchemyError as exc:
            raise PersistenceError("Failed listing rollback records.") from exc
