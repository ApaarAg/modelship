"""Read-only prediction telemetry REST routes."""

from fastapi import APIRouter, Depends, Query

from modelship.control_plane.pagination import PaginatedResponse, PaginationParams
from modelship.control_plane.schemas.deployments import PredictionItem
from modelship.control_plane.security.authorization import AuthenticatedActor, require_permission
from modelship.control_plane.security.permissions import Permission
from modelship.control_plane.services.deployment_service import DeploymentService
from modelship.control_plane.services.factory import get_deployment_service

router = APIRouter(prefix="/v1/predictions", tags=["predictions"])


@router.get("", response_model=PaginatedResponse[PredictionItem])
def list_predictions(
    deployment_id: str | None = Query(default=None),
    release_id: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    pagination: PaginationParams = Depends(),  # noqa: B008
    _: AuthenticatedActor = Depends(require_permission(Permission.PREDICTIONS_READ)),  # noqa: B008
    service: DeploymentService = Depends(get_deployment_service),  # noqa: B008
) -> PaginatedResponse[PredictionItem]:
    return service.list_predictions(  # type: ignore[return-value]
        deployment_id=deployment_id,
        release_id=release_id,
        status=status_filter,
        pagination=pagination,
    )


@router.get("/{prediction_id}", response_model=PredictionItem)
def get_prediction(
    prediction_id: str,
    _: AuthenticatedActor = Depends(require_permission(Permission.PREDICTIONS_READ)),  # noqa: B008
    service: DeploymentService = Depends(get_deployment_service),  # noqa: B008
) -> PredictionItem:
    return PredictionItem.model_validate(service.get_prediction(prediction_id))
