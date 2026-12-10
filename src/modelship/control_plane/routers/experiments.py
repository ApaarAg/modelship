"""Experiment, training run, and model catalog REST routes."""

from fastapi import APIRouter, Depends, Query

from modelship.control_plane.pagination import PaginatedResponse, PaginationParams
from modelship.control_plane.schemas.experiments import (
    ExperimentDetailResponse,
    ExperimentRunItem,
    ExperimentSummaryItem,
    ModelDetailResponse,
    ModelItem,
    RunArtifactsResponse,
    RunMetricsResponse,
)
from modelship.control_plane.security.authorization import AuthenticatedActor, require_permission
from modelship.control_plane.security.permissions import Permission
from modelship.control_plane.services.experiment_service import ExperimentService
from modelship.control_plane.services.factory import get_experiment_service

router = APIRouter(prefix="/v1", tags=["experiments-and-models"])


@router.get("/experiments", response_model=PaginatedResponse[ExperimentSummaryItem])
def list_experiments(
    pagination: PaginationParams = Depends(),  # noqa: B008
    _: AuthenticatedActor = Depends(require_permission(Permission.EXPERIMENTS_READ)),  # noqa: B008
    service: ExperimentService = Depends(get_experiment_service),  # noqa: B008
) -> PaginatedResponse[ExperimentSummaryItem]:
    return service.list_experiments(pagination)  # type: ignore[return-value]


@router.get("/experiments/{experiment_id}", response_model=ExperimentDetailResponse)
def get_experiment(
    experiment_id: str,
    _: AuthenticatedActor = Depends(require_permission(Permission.EXPERIMENTS_READ)),  # noqa: B008
    service: ExperimentService = Depends(get_experiment_service),  # noqa: B008
) -> ExperimentDetailResponse:
    return ExperimentDetailResponse.model_validate(service.get_experiment(experiment_id))


@router.get(
    "/experiments/{experiment_id}/runs",
    response_model=PaginatedResponse[ExperimentRunItem],
)
def list_experiment_runs(
    experiment_id: str,
    architecture: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    pagination: PaginationParams = Depends(),  # noqa: B008
    _: AuthenticatedActor = Depends(require_permission(Permission.EXPERIMENTS_READ)),  # noqa: B008
    service: ExperimentService = Depends(get_experiment_service),  # noqa: B008
) -> PaginatedResponse[ExperimentRunItem]:
    return service.list_experiment_runs(  # type: ignore[return-value]
        experiment_id,
        architecture=architecture,
        status=status_filter,
        pagination=pagination,
    )


@router.get("/runs", response_model=PaginatedResponse[ExperimentRunItem])
def list_runs(
    experiment_name: str | None = Query(default=None),
    architecture: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    model_id: str | None = Query(default=None),
    pagination: PaginationParams = Depends(),  # noqa: B008
    _: AuthenticatedActor = Depends(require_permission(Permission.EXPERIMENTS_READ)),  # noqa: B008
    service: ExperimentService = Depends(get_experiment_service),  # noqa: B008
) -> PaginatedResponse[ExperimentRunItem]:
    return service.list_runs(  # type: ignore[return-value]
        experiment_name=experiment_name,
        architecture=architecture,
        status=status_filter,
        model_id=model_id,
        pagination=pagination,
    )


@router.get("/runs/{run_id}", response_model=ExperimentRunItem)
def get_run(
    run_id: str,
    _: AuthenticatedActor = Depends(require_permission(Permission.EXPERIMENTS_READ)),  # noqa: B008
    service: ExperimentService = Depends(get_experiment_service),  # noqa: B008
) -> ExperimentRunItem:
    return ExperimentRunItem.model_validate(service.get_run(run_id))


@router.get("/runs/{run_id}/metrics", response_model=RunMetricsResponse)
def get_run_metrics(
    run_id: str,
    _: AuthenticatedActor = Depends(require_permission(Permission.EXPERIMENTS_READ)),  # noqa: B008
    service: ExperimentService = Depends(get_experiment_service),  # noqa: B008
) -> RunMetricsResponse:
    return RunMetricsResponse.model_validate(service.get_run_metrics(run_id))


@router.get("/runs/{run_id}/artifacts", response_model=RunArtifactsResponse)
def get_run_artifacts(
    run_id: str,
    _: AuthenticatedActor = Depends(require_permission(Permission.EXPERIMENTS_READ)),  # noqa: B008
    service: ExperimentService = Depends(get_experiment_service),  # noqa: B008
) -> RunArtifactsResponse:
    return RunArtifactsResponse.model_validate(service.get_run_artifacts(run_id))


@router.get("/models", response_model=PaginatedResponse[ModelItem])
def list_models(
    task: str | None = Query(default=None),
    framework: str | None = Query(default=None),
    pagination: PaginationParams = Depends(),  # noqa: B008
    _: AuthenticatedActor = Depends(require_permission(Permission.MODELS_READ)),  # noqa: B008
    service: ExperimentService = Depends(get_experiment_service),  # noqa: B008
) -> PaginatedResponse[ModelItem]:
    return service.list_models(task=task, framework=framework, pagination=pagination)  # type: ignore[return-value]


@router.get("/models/{model_id}", response_model=ModelDetailResponse)
def get_model(
    model_id: str,
    _: AuthenticatedActor = Depends(require_permission(Permission.MODELS_READ)),  # noqa: B008
    service: ExperimentService = Depends(get_experiment_service),  # noqa: B008
) -> ModelDetailResponse:
    return ModelDetailResponse.model_validate(service.get_model(model_id))
