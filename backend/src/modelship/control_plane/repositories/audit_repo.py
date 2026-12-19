"""Append-only durable audit log repository for Control Plane security and lifecycle events."""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from modelship.control_plane.db import ControlPlaneAuditLogORM
from modelship.control_plane.repositories.helpers import (
    execute_paginated_select,
    to_utc_iso,
    utc_now,
)
from modelship.exceptions import PersistenceError


def _row_to_audit(row: ControlPlaneAuditLogORM) -> dict[str, Any]:
    return {
        "event_id": row.event_id,
        "actor_id": row.actor_id,
        "actor_role": row.actor_role,
        "action": row.action,
        "resource_type": row.resource_type,
        "resource_id": row.resource_id,
        "outcome": row.outcome,
        "reason": row.reason,
        "request_id": row.request_id,
        "details": dict(row.details_json),
        "occurred_at": to_utc_iso(row.occurred_at) or "",
    }


class AuditLogRepository:
    """Append-only persistence layer for security and release governance audit records."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def append_event(
        self,
        *,
        actor_id: str,
        actor_role: str | None,
        action: str,
        resource_type: str,
        resource_id: str | None,
        outcome: str,
        request_id: str,
        reason: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        eid = f"aud_{uuid.uuid4().hex[:16]}"
        try:
            with self._session_factory() as session, session.begin():
                row = ControlPlaneAuditLogORM(
                    event_id=eid,
                    actor_id=actor_id,
                    actor_role=actor_role,
                    action=action,
                    resource_type=resource_type,
                    resource_id=resource_id,
                    outcome=outcome,
                    reason=reason,
                    request_id=request_id,
                    details_json=dict(details or {}),
                    occurred_at=now,
                )
                session.add(row)
                session.flush()
                return _row_to_audit(row)
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed recording audit event '{action}'.") from exc

    def list_events(
        self,
        *,
        actor_id: str | None = None,
        action: str | None = None,
        resource_type: str | None = None,
        resource_id: str | None = None,
        outcome: str | None = None,
        sort_order: str = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        try:
            with self._session_factory() as session:
                stmt = select(ControlPlaneAuditLogORM)
                if actor_id is not None:
                    stmt = stmt.where(ControlPlaneAuditLogORM.actor_id == actor_id)
                if action is not None:
                    stmt = stmt.where(ControlPlaneAuditLogORM.action == action)
                if resource_type is not None:
                    stmt = stmt.where(ControlPlaneAuditLogORM.resource_type == resource_type)
                if resource_id is not None:
                    stmt = stmt.where(ControlPlaneAuditLogORM.resource_id == resource_id)
                if outcome is not None:
                    stmt = stmt.where(ControlPlaneAuditLogORM.outcome == outcome)
                order_col = (
                    ControlPlaneAuditLogORM.occurred_at.asc()
                    if sort_order == "asc"
                    else ControlPlaneAuditLogORM.occurred_at.desc()
                )
                stmt = stmt.order_by(order_col, ControlPlaneAuditLogORM.event_id.asc())
                rows, total = execute_paginated_select(session, stmt, limit=limit, offset=offset)
                return [_row_to_audit(r) for r in rows], total
        except SQLAlchemyError as exc:
            raise PersistenceError("Failed querying audit logs.") from exc
