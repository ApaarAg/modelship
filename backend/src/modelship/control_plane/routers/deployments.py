"""Deployment lifecycle REST routes."""

from fastapi import APIRouter, Depends, Query, Request, status

from modelship.control_plane.dependencies import enforce_write_rate_limit
from modelship.control_plane.pagination import PaginatedResponse, PaginationParams
from modelship.control_plane.schemas.deployments import (
    CreateDeploymentRequest,
    DeploymentItem,
    DeploymentStopResponse,
)
from modelship.control_plane.security.authorization import AuthenticatedActor, require_permission
from modelship.control_plane.security.permissions import Permission
from modelship.control_plane.services.deployment_service import DeploymentService
from modelship.control_plane.services.factory import get_deployment_service

router = APIRouter(prefix="/v1/deployments", tags=["deployments"])


@router.get("", response_model=PaginatedResponse[DeploymentItem])
def list_deployments(
    environment: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    release_id: str | None = Query(default=None),
    pagination: PaginationParams = Depends(),  # noqa: B008
    _: AuthenticatedActor = Depends(require_permission(Permission.DEPLOYMENTS_READ)),  # noqa: B008
    service: DeploymentService = Depends(get_deployment_service),  # noqa: B008
) -> PaginatedResponse[DeploymentItem]:
    return service.list_deployments(  # type: ignore[return-value]
        environment=environment,
        status=status_filter,
        release_id=release_id,
        pagination=pagination,
    )


@router.post(
    "",
    response_model=DeploymentItem,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_write_rate_limit)],
)
def create_deployment(
    request: Request,
    payload: CreateDeploymentRequest,
    actor: AuthenticatedActor = Depends(require_permission(Permission.DEPLOYMENTS_MANAGE)),  # noqa: B008
    service: DeploymentService = Depends(get_deployment_service),  # noqa: B008
) -> DeploymentItem:
    row = service.create_deployment(
        payload,
        actor_id=actor.user_id,
        actor_role=actor.role,
        request_id=getattr(request.state, "request_id", ""),
    )
    return DeploymentItem.model_validate(row)


@router.get("/active", response_model=DeploymentItem)
def get_active_deployment(
    environment: str = Query(default="staging"),
    _: AuthenticatedActor = Depends(require_permission(Permission.DEPLOYMENTS_READ)),  # noqa: B008
    service: DeploymentService = Depends(get_deployment_service),  # noqa: B008
) -> DeploymentItem:
    return DeploymentItem.model_validate(service.get_active_deployment(environment=environment))


@router.get("/{deployment_id}", response_model=DeploymentItem)
def get_deployment(
    deployment_id: str,
    _: AuthenticatedActor = Depends(require_permission(Permission.DEPLOYMENTS_READ)),  # noqa: B008
    service: DeploymentService = Depends(get_deployment_service),  # noqa: B008
) -> DeploymentItem:
    return DeploymentItem.model_validate(service.get_deployment(deployment_id))


@router.post(
    "/{deployment_id}/stop",
    response_model=DeploymentStopResponse,
    dependencies=[Depends(enforce_write_rate_limit)],
)
def stop_deployment(
    request: Request,
    deployment_id: str,
    actor: AuthenticatedActor = Depends(require_permission(Permission.DEPLOYMENTS_MANAGE)),  # noqa: B008
    service: DeploymentService = Depends(get_deployment_service),  # noqa: B008
) -> DeploymentStopResponse:
    res = service.stop_deployment(
        deployment_id,
        actor_id=actor.user_id,
        actor_role=actor.role,
        request_id=getattr(request.state, "request_id", ""),
    )
    return DeploymentStopResponse.model_validate(res)
