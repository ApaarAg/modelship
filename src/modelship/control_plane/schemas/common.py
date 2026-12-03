"""Shared Control Plane response, health, and error schemas."""

from pydantic import BaseModel, ConfigDict, Field


class HealthLiveResponse(BaseModel):
    """Liveness probe response independent of database connectivity."""

    model_config = ConfigDict(extra="forbid")

    status: str = "alive"
    service: str = "modelship-control-plane"
    version: str


class ControlPlaneHealthReadyResponse(BaseModel):
    """Readiness probe verifying database connectivity and migrated schema."""

    model_config = ConfigDict(extra="forbid")

    status: str
    ready: bool
    database_configured: bool
    database_healthy: bool
    schema_ready: bool
    environment: str
    detail: str


class ControlPlaneInfoResponse(BaseModel):
    """Safe runtime metadata and frontend capability contract for the Control Plane."""

    model_config = ConfigDict(extra="forbid")

    service: str = "modelship-control-plane"
    version: str
    api_prefix: str = "/v1"
    environment: str
    database_configured: bool
    auth_mode: str = "jwt-bearer"
    supported_roles: list[str] = Field(default_factory=lambda: ["viewer", "operator", "approver"])
    cors_enabled: bool


class ControlPlaneErrorResponse(BaseModel):
    """Client-safe error envelope (never exposes tracebacks, SQL, or secrets)."""

    model_config = ConfigDict(extra="forbid")

    request_id: str
    error_code: str
    message: str
