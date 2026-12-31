"""Monitoring status, drift, delayed labels, performance, and alerting REST routes."""

from typing import Any

from fastapi import APIRouter, Depends, Query, Request

from modelship.control_plane.dependencies import enforce_write_rate_limit
from modelship.control_plane.pagination import PaginatedResponse, PaginationParams
from modelship.control_plane.schemas.monitoring import (
    EvaluateDriftRequest,
    EvaluateDriftResponse,
    EvaluatePerformanceRequest,
    EvaluatePerformanceResponse,
    IngestLabelsRequest,
    IngestLabelsResponse,
    MonitoringStatusResponse,
    ResolveAlertRequest,
)
from modelship.control_plane.security.authorization import AuthenticatedActor, require_permission
from modelship.control_plane.security.permissions import Permission
from modelship.control_plane.services.factory import get_monitoring_service
from modelship.control_plane.services.monitoring_service import MonitoringService

router = APIRouter(prefix="/v1/monitoring", tags=["monitoring"])


@router.get("/status", response_model=MonitoringStatusResponse)
def get_monitoring_status(
    deployment_id: str | None = Query(default=None),
    environment: str = Query(default="staging"),
    _: AuthenticatedActor = Depends(require_permission(Permission.MONITORING_READ)),  # noqa: B008
    service: MonitoringService = Depends(get_monitoring_service),  # noqa: B008
) -> MonitoringStatusResponse:
    return MonitoringStatusResponse.model_validate(
        service.get_status(deployment_id=deployment_id, environment=environment)
    )


@router.get("/snapshots", response_model=PaginatedResponse[dict[str, Any]])
def list_snapshots(
    deployment_id: str = Query(..., min_length=1),
    pagination: PaginationParams = Depends(),  # noqa: B008
    _: AuthenticatedActor = Depends(require_permission(Permission.MONITORING_READ)),  # noqa: B008
    service: MonitoringService = Depends(get_monitoring_service),  # noqa: B008
) -> PaginatedResponse[dict[str, Any]]:
    return service.list_snapshots(deployment_id=deployment_id, pagination=pagination)


@router.get("/drift", response_model=PaginatedResponse[dict[str, Any]])
def list_drift(
    deployment_id: str = Query(..., min_length=1),
    scope: str | None = Query(default=None),
    pagination: PaginationParams = Depends(),  # noqa: B008
    _: AuthenticatedActor = Depends(require_permission(Permission.MONITORING_READ)),  # noqa: B008
    service: MonitoringService = Depends(get_monitoring_service),  # noqa: B008
) -> PaginatedResponse[dict[str, Any]]:
    return service.list_drift(deployment_id=deployment_id, scope=scope, pagination=pagination)


@router.get("/performance", response_model=PaginatedResponse[dict[str, Any]])
def list_performance(
    deployment_id: str = Query(..., min_length=1),
    pagination: PaginationParams = Depends(),  # noqa: B008
    _: AuthenticatedActor = Depends(require_permission(Permission.MONITORING_READ)),  # noqa: B008
    service: MonitoringService = Depends(get_monitoring_service),  # noqa: B008
) -> PaginatedResponse[dict[str, Any]]:
    return service.list_performance(deployment_id=deployment_id, pagination=pagination)


@router.get("/alerts", response_model=PaginatedResponse[dict[str, Any]])
def list_alerts(
    deployment_id: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    severity: str | None = Query(default=None),
    pagination: PaginationParams = Depends(),  # noqa: B008
    _: AuthenticatedActor = Depends(require_permission(Permission.ALERTS_READ)),  # noqa: B008
    service: MonitoringService = Depends(get_monitoring_service),  # noqa: B008
) -> PaginatedResponse[dict[str, Any]]:
    return service.list_alerts(
        deployment_id=deployment_id,
        status=status_filter,
        severity=severity,
        pagination=pagination,
    )


@router.get("/alerts/{alert_id}", response_model=dict[str, Any])
def get_alert(
    alert_id: str,
    _: AuthenticatedActor = Depends(require_permission(Permission.ALERTS_READ)),  # noqa: B008
    service: MonitoringService = Depends(get_monitoring_service),  # noqa: B008
) -> dict[str, Any]:
    return service.get_alert(alert_id)


_DEP_LABELS_WRITE = require_permission(Permission.MONITORING_LABELS_WRITE)
_DEP_MONITOR_EVAL = require_permission(Permission.MONITORING_EVALUATE)


@router.post(
    "/labels",
    response_model=IngestLabelsResponse,
    dependencies=[Depends(enforce_write_rate_limit)],
)
def ingest_labels(
    request: Request,
    payload: IngestLabelsRequest,
    actor: AuthenticatedActor = Depends(_DEP_LABELS_WRITE),  # noqa: B008
    service: MonitoringService = Depends(get_monitoring_service),  # noqa: B008
) -> IngestLabelsResponse:
    res = service.ingest_labels(
        labels=payload.labels,
        skip_duplicates=payload.skip_duplicates,
        actor_id=actor.user_id,
        actor_role=actor.role,
        request_id=getattr(request.state, "request_id", ""),
    )
    return IngestLabelsResponse.model_validate(res)


@router.post(
    "/drift/evaluate",
    response_model=EvaluateDriftResponse,
    dependencies=[Depends(enforce_write_rate_limit)],
)
def evaluate_drift(
    request: Request,
    payload: EvaluateDriftRequest,
    actor: AuthenticatedActor = Depends(_DEP_MONITOR_EVAL),  # noqa: B008
    service: MonitoringService = Depends(get_monitoring_service),  # noqa: B008
) -> EvaluateDriftResponse:
    res = service.evaluate_drift(
        deployment_id=payload.deployment_id,
        scope=payload.scope,
        reference_profile=payload.reference_profile,
        current_input=payload.current_input,
        current_prediction=payload.current_prediction,
        drift_thresholds=payload.drift_thresholds,
        evaluate_alerts=payload.evaluate_alerts,
        alert_thresholds=payload.alert_thresholds,
        actor_id=actor.user_id,
        actor_role=actor.role,
        request_id=getattr(request.state, "request_id", ""),
    )
    return EvaluateDriftResponse.model_validate(res)


@router.post(
    "/performance/evaluate",
    response_model=EvaluatePerformanceResponse,
    dependencies=[Depends(enforce_write_rate_limit)],
)
def evaluate_performance(
    request: Request,
    payload: EvaluatePerformanceRequest,
    actor: AuthenticatedActor = Depends(_DEP_MONITOR_EVAL),  # noqa: B008
    service: MonitoringService = Depends(get_monitoring_service),  # noqa: B008
) -> EvaluatePerformanceResponse:
    res = service.evaluate_performance(
        deployment_id=payload.deployment_id,
        task=payload.task,
        min_samples=payload.min_samples,
        class_labels=payload.class_labels,
        evaluate_alerts=payload.evaluate_alerts,
        alert_thresholds=payload.alert_thresholds,
        actor_id=actor.user_id,
        actor_role=actor.role,
        request_id=getattr(request.state, "request_id", ""),
    )
    return EvaluatePerformanceResponse.model_validate(res)


@router.post(
    "/alerts/{alert_id}/resolve",
    response_model=dict[str, Any],
    dependencies=[Depends(enforce_write_rate_limit)],
)
def resolve_alert(
    request: Request,
    alert_id: str,
    payload: ResolveAlertRequest,
    actor: AuthenticatedActor = Depends(require_permission(Permission.ALERTS_RESOLVE)),  # noqa: B008
    service: MonitoringService = Depends(get_monitoring_service),  # noqa: B008
) -> dict[str, Any]:
    return service.resolve_alert(
        alert_id,
        note=payload.note,
        actor_id=actor.user_id,
        actor_role=actor.role,
        request_id=getattr(request.state, "request_id", ""),
    )
