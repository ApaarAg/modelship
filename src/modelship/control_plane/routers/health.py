"""Health, readiness, and Control Plane capability endpoints."""

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse

from modelship.control_plane.dependencies import ControlPlaneState, get_cp_state
from modelship.control_plane.schemas.common import (
    ControlPlaneHealthReadyResponse,
    ControlPlaneInfoResponse,
    HealthLiveResponse,
)
from modelship.version import __version__

router = APIRouter(tags=["control-plane"])


@router.get("/health/live", response_model=HealthLiveResponse)
def health_live() -> HealthLiveResponse:
    """Liveness check independent of external DB or runtime state."""
    return HealthLiveResponse(version=__version__)


@router.get(
    "/health/ready",
    response_model=ControlPlaneHealthReadyResponse,
    responses={503: {"model": ControlPlaneHealthReadyResponse}},
)
def health_ready(state: ControlPlaneState = Depends(get_cp_state)) -> JSONResponse:  # noqa: B008
    """Readiness check verifying database connectivity and migrated Control Plane schema."""
    db_cfg, db_ok, schema_ok, detail = state.check_readiness()
    ready = db_cfg and db_ok and schema_ok
    payload = ControlPlaneHealthReadyResponse(
        status="ready" if ready else "not_ready",
        ready=ready,
        database_configured=db_cfg,
        database_healthy=db_ok,
        schema_ready=schema_ok,
        environment=state.settings.environment,
        detail=detail,
    )
    http_code = status.HTTP_200_OK if ready else status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(status_code=http_code, content=payload.model_dump(mode="python"))


@router.get("/v1/control-plane/info", response_model=ControlPlaneInfoResponse)
def control_plane_info(
    state: ControlPlaneState = Depends(get_cp_state),  # noqa: B008
) -> ControlPlaneInfoResponse:
    """Return safe Control Plane metadata and frontend contract info."""
    return ControlPlaneInfoResponse(
        version=__version__,
        environment=state.settings.environment,
        database_configured=bool(state.database_url),
        cors_enabled=bool(state.settings.cors_origins),
    )
