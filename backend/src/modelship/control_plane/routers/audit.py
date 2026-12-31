"""Audit log query routes (approver role)."""

from fastapi import APIRouter, Depends, Query

from modelship.control_plane.dependencies import (
    ControlPlaneState,
    get_cp_state,
    require_session_factory,
)
from modelship.control_plane.pagination import PaginatedResponse, build_paginated_response
from modelship.control_plane.repositories.audit_repo import AuditLogRepository
from modelship.control_plane.schemas.audit import AuditLogRecordSchema
from modelship.control_plane.security.authorization import (
    AuthenticatedActor,
    require_permission,
)
from modelship.control_plane.security.permissions import Permission

router = APIRouter(prefix="/v1/audit-logs", tags=["audit"])


@router.get("", response_model=PaginatedResponse[AuditLogRecordSchema])
def list_audit_logs(
    actor_id: str | None = Query(default=None),
    action: str | None = Query(default=None),
    resource_type: str | None = Query(default=None),
    resource_id: str | None = Query(default=None),
    outcome: str | None = Query(default=None),
    sort_order: str = Query(default="desc", pattern="^(asc|desc)$"),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _actor: AuthenticatedActor = Depends(require_permission(Permission.AUDIT_READ)),  # noqa: B008
    state: ControlPlaneState = Depends(get_cp_state),  # noqa: B008
) -> PaginatedResponse[AuditLogRecordSchema]:
    """Return paginated, filtered Control Plane audit trail entries."""
    sf = require_session_factory(state)
    rows, total = AuditLogRepository(sf).list_events(
        actor_id=actor_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        outcome=outcome,
        sort_order=sort_order,
        limit=limit,
        offset=offset,
    )
    items = [AuditLogRecordSchema.model_validate(r) for r in rows]
    return build_paginated_response(items, limit=limit, offset=offset, total=total)
