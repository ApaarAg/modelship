"""Transactional repository for server-managed SoD approval requests."""

import uuid
from typing import Any

from sqlalchemy import update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from modelship.control_plane.db import ControlPlaneApprovalRequestORM
from modelship.control_plane.repositories.helpers import to_utc_iso, utc_now
from modelship.exceptions import (
    AuthorizationError,
    ConflictError,
    PersistenceError,
    ResourceNotFoundError,
)


def _row_to_approval(row: ControlPlaneApprovalRequestORM) -> dict[str, Any]:
    return {
        "request_id": row.request_id,
        "action_type": row.action_type,
        "target_release_id": row.target_release_id,
        "target_environment": row.target_environment,
        "requested_by_user_id": row.requested_by_user_id,
        "requested_by_username": row.requested_by_username,
        "reason": row.reason,
        "status": row.status,
        "consumed_resource_id": row.consumed_resource_id,
        "created_at": to_utc_iso(row.created_at) or "",
        "consumed_at": to_utc_iso(row.consumed_at),
    }


class ApprovalRequestRepository:
    """Persists single-use approval requests binding requester identity server-side."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def create_request(
        self,
        *,
        action_type: str,
        target_release_id: str,
        target_environment: str,
        requested_by_user_id: str,
        requested_by_username: str,
        reason: str,
    ) -> dict[str, Any]:
        req_id = f"apr_{uuid.uuid4().hex[:14]}"
        now = utc_now()
        try:
            with self._session_factory() as session, session.begin():
                row = ControlPlaneApprovalRequestORM(
                    request_id=req_id,
                    action_type=action_type,
                    target_release_id=target_release_id,
                    target_environment=target_environment,
                    requested_by_user_id=requested_by_user_id,
                    requested_by_username=requested_by_username,
                    reason=reason,
                    status="PENDING",
                    consumed_resource_id=None,
                    created_at=now,
                    consumed_at=None,
                )
                session.add(row)
                session.flush()
                return _row_to_approval(row)
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed creating approval request: {type(exc).__name__}"
            ) from exc

    def validate_request_for_approval(
        self,
        request_id: str,
        *,
        action_type: str,
        target_release_id: str,
        target_environment: str,
        approver_user_id: str,
        approver_username: str,
        require_distinct_actor: bool,
    ) -> dict[str, Any]:
        """Validate request eligibility and actor separation before authorization creation."""
        try:
            with self._session_factory() as session:
                row = session.get(ControlPlaneApprovalRequestORM, request_id)
                if row is None:
                    raise ResourceNotFoundError(
                        f"Approval request '{request_id}' was not found.",
                        details={"approval_request_id": request_id},
                    )
                if row.status != "PENDING":
                    raise ConflictError(
                        f"Approval request '{request_id}' is already {row.status}.",
                        details={"approval_request_id": request_id, "status": row.status},
                    )
                if (
                    row.action_type != action_type
                    or row.target_release_id != target_release_id
                    or row.target_environment != target_environment
                ):
                    raise AuthorizationError(
                        f"Approval request '{request_id}' does not match "
                        f"{action_type} for '{target_release_id}' in '{target_environment}'.",
                        details={"approval_request_id": request_id},
                    )
                if require_distinct_actor and (
                    row.requested_by_user_id == approver_user_id
                    or row.requested_by_username == approver_username
                ):
                    raise AuthorizationError(
                        "Team separation-of-duties requires approved_by distinct from "
                        "requested_by.",
                        details={
                            "requested_by": row.requested_by_username,
                            "approved_by": approver_username,
                        },
                    )
                return _row_to_approval(row)
        except (ResourceNotFoundError, ConflictError, AuthorizationError):
            raise
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed validating approval request '{request_id}': {type(exc).__name__}"
            ) from exc

    def mark_consumed(
        self,
        request_id: str,
        *,
        consumed_resource_id: str,
    ) -> dict[str, Any]:
        """Atomically consume a PENDING approval request so it cannot be replayed."""
        now = utc_now()
        try:
            with self._session_factory() as session, session.begin():
                stmt = (
                    update(ControlPlaneApprovalRequestORM)
                    .where(
                        ControlPlaneApprovalRequestORM.request_id == request_id,
                        ControlPlaneApprovalRequestORM.status == "PENDING",
                    )
                    .values(
                        status="CONSUMED",
                        consumed_resource_id=consumed_resource_id,
                        consumed_at=now,
                    )
                )
                res = session.execute(stmt)
                if res.rowcount == 0:
                    existing = session.get(ControlPlaneApprovalRequestORM, request_id)
                    if existing is None:
                        raise ResourceNotFoundError(
                            f"Approval request '{request_id}' was not found.",
                            details={"approval_request_id": request_id},
                        )
                    raise ConflictError(
                        f"Approval request '{request_id}' is already {existing.status}.",
                        details={"approval_request_id": request_id, "status": existing.status},
                    )
                updated = session.get(ControlPlaneApprovalRequestORM, request_id)
                assert updated is not None
                return _row_to_approval(updated)
        except (ResourceNotFoundError, ConflictError):
            raise
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed consuming approval request '{request_id}': {type(exc).__name__}"
            ) from exc
