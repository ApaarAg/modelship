"""FastAPI routers exposed by the ModelShip Control Plane."""

from modelship.control_plane.routers.audit import router as audit_router
from modelship.control_plane.routers.auth import router as auth_router
from modelship.control_plane.routers.candidates import router as candidates_router
from modelship.control_plane.routers.deployments import router as deployments_router
from modelship.control_plane.routers.experiments import router as experiments_router
from modelship.control_plane.routers.exports import router as exports_router
from modelship.control_plane.routers.health import router as health_router
from modelship.control_plane.routers.jobs import router as jobs_router
from modelship.control_plane.routers.monitoring import router as monitoring_router
from modelship.control_plane.routers.predictions import router as predictions_router
from modelship.control_plane.routers.releases import router as releases_router
from modelship.control_plane.routers.rollbacks import router as rollbacks_router

__all__ = [
    "audit_router",
    "auth_router",
    "candidates_router",
    "deployments_router",
    "experiments_router",
    "exports_router",
    "health_router",
    "jobs_router",
    "monitoring_router",
    "predictions_router",
    "releases_router",
    "rollbacks_router",
]
