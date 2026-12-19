"""Rollback authorization, inspection, and safe execution routes."""

from fastapi import APIRouter, Depends, Query, Request, status

from modelship.control_plane.dependencies import enforce_write_rate_limit
from modelship.control_plane.pagination import PaginatedResponse, PaginationParams
from modelship.control_plane.schemas.releases import ApprovalRequestItem
from modelship.control_plane.schemas.rollbacks import (
    AuthorizeRollbackRequest,
    CreateRollbackRequestBody,
    ExecuteRollbackRequest,
    RollbackItem,
)
from modelship.control_plane.security.authorization import AuthenticatedActor, require_permission
from modelship.control_plane.security.permissions import Permission
from modelship.control_plane.services.factory import get_rollback_service
from modelship.control_plane.services.rollback_service import RollbackService

router = APIRouter(prefix="/v1/rollbacks", tags=["rollbacks"])

_DEP_RB_REQ = require_permission(Permission.DEPLOYMENTS_MANAGE)
_DEP_RB_AUTH = require_permission(Permission.ROLLBACKS_AUTHORIZE)
_DEP_RB_EXEC = require_permission(Permission.ROLLBACKS_EXECUTE)
_DEP_RB_READ = require_permission(Permission.ROLLBACKS_READ)


@router.get("", response_model=PaginatedResponse[RollbackItem])
def list_rollbacks(
    environment: str | None = Query(default=None),
    execution_status: str | None = Query(default=None),
    pagination: PaginationParams = Depends(),  # noqa: B008
    _: AuthenticatedActor = Depends(_DEP_RB_READ),  # noqa: B008
    service: RollbackService = Depends(get_rollback_service),  # noqa: B008
) -> PaginatedResponse[RollbackItem]:
    return service.list_rollbacks(  # type: ignore[return-value]
        environment=environment,
        execution_status=execution_status,
        pagination=pagination,
    )


@router.get("/requests", response_model=PaginatedResponse[ApprovalRequestItem])
def list_rollback_requests(
    status_filter: str | None = Query(default=None, alias="status"),
    target_release_id: str | None = Query(default=None),
    environment: str | None = Query(default=None),
    pagination: PaginationParams = Depends(),  # noqa: B008
    _: AuthenticatedActor = Depends(_DEP_RB_READ),  # noqa: B008
    service: RollbackService = Depends(get_rollback_service),  # noqa: B008
) -> PaginatedResponse[ApprovalRequestItem]:
    return service.list_rollback_requests(  # type: ignore[return-value]
        status=status_filter,
        target_release_id=target_release_id,
        environment=environment,
        pagination=pagination,
    )


@router.post(
    "/requests",
    response_model=ApprovalRequestItem,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_write_rate_limit)],
)
def request_rollback(
    request: Request,
    payload: CreateRollbackRequestBody,
    actor: AuthenticatedActor = Depends(_DEP_RB_REQ),  # noqa: B008
    service: RollbackService = Depends(get_rollback_service),  # noqa: B008
) -> ApprovalRequestItem:
    row = service.request_rollback(
        payload,
        actor_id=actor.user_id,
        actor_username=actor.username,
        actor_role=actor.role,
        request_id=getattr(request.state, "request_id", ""),
    )
    return ApprovalRequestItem.model_validate(row)


@router.post(
    "/authorize",
    response_model=RollbackItem,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_write_rate_limit)],
)
def authorize_rollback(
    request: Request,
    payload: AuthorizeRollbackRequest,
    actor: AuthenticatedActor = Depends(_DEP_RB_AUTH),  # noqa: B008
    service: RollbackService = Depends(get_rollback_service),  # noqa: B008
) -> RollbackItem:
    row = service.authorize_rollback(
        payload,
        actor_id=actor.user_id,
        actor_username=actor.username,
        actor_role=actor.role,
        request_id=getattr(request.state, "request_id", ""),
    )
    return RollbackItem.model_validate(row)


@router.post(
    "/{rollback_id}/execute",
    response_model=RollbackItem,
    dependencies=[Depends(enforce_write_rate_limit)],
)
def execute_rollback(
    request: Request,
    rollback_id: str,
    payload: ExecuteRollbackRequest,
    actor: AuthenticatedActor = Depends(_DEP_RB_EXEC),  # noqa: B008
    service: RollbackService = Depends(get_rollback_service),  # noqa: B008
) -> RollbackItem:
    row = service.execute_rollback(
        rollback_id,
        payload,
        actor_id=actor.user_id,
        actor_username=actor.username,
        actor_role=actor.role,
        request_id=getattr(request.state, "request_id", ""),
    )
    return RollbackItem.model_validate(row)


@router.get("/{rollback_id}", response_model=RollbackItem)
def get_rollback(
    rollback_id: str,
    _: AuthenticatedActor = Depends(_DEP_RB_READ),  # noqa: B008
    service: RollbackService = Depends(get_rollback_service),  # noqa: B008
) -> RollbackItem:
    return RollbackItem.model_validate(service.get_rollback(rollback_id))
