"""Background job inspection and Prometheus metrics REST routes."""

from fastapi import APIRouter, Depends, Query, Response

from modelship.control_plane.jobs.metrics import format_prometheus_snapshot
from modelship.control_plane.schemas.candidates import JobResponse
from modelship.control_plane.security.authorization import AuthenticatedActor, require_permission
from modelship.control_plane.security.permissions import Permission
from modelship.control_plane.services.factory import get_job_service
from modelship.control_plane.services.job_service import JobService
from modelship.monitor.metrics import PROMETHEUS_CONTENT_TYPE

router = APIRouter(prefix="/v1/jobs", tags=["jobs"])


@router.get("/metrics")
def get_job_metrics(
    _: AuthenticatedActor = Depends(require_permission(Permission.CANDIDATES_READ)),  # noqa: B008
    service: JobService = Depends(get_job_service),  # noqa: B008
) -> Response:
    """Expose bounded-label Prometheus job queue metrics computed from shared DB state."""
    return Response(
        content=format_prometheus_snapshot(service.get_metrics_snapshot()),
        media_type=PROMETHEUS_CONTENT_TYPE,
    )


@router.get("", response_model=list[JobResponse])
def list_jobs(
    resource_id: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=20, ge=1, le=100),
    _: AuthenticatedActor = Depends(require_permission(Permission.CANDIDATES_READ)),  # noqa: B008
    service: JobService = Depends(get_job_service),  # noqa: B008
) -> list[JobResponse]:
    rows = service.list_jobs(resource_id=resource_id, status=status_filter, limit=limit)
    return [JobResponse.model_validate(r) for r in rows]


@router.get("/{job_id}", response_model=JobResponse)
def get_job(
    job_id: str,
    _: AuthenticatedActor = Depends(require_permission(Permission.CANDIDATES_READ)),  # noqa: B008
    service: JobService = Depends(get_job_service),  # noqa: B008
) -> JobResponse:
    return JobResponse.model_validate(service.get_job(job_id))
