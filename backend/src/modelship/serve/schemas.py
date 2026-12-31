"""Pydantic request and response schemas for the ModelShip inference API."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from modelship.contracts.models import FeatureSpec


class HealthLiveResponse(BaseModel):
    """Liveness probe response (independent of database or runtime state)."""

    model_config = ConfigDict(extra="forbid")

    status: str = "alive"
    service: str = "modelship-serve"
    version: str


class HealthReadyResponse(BaseModel):
    """Readiness probe response reflecting package verification, runtime, and optional DB."""

    model_config = ConfigDict(extra="forbid")

    status: str
    ready: bool
    runtime_healthy: bool
    package_verified: bool
    database_healthy: bool | None = None
    release_id: str | None = None
    deployment_id: str | None = None
    detail: str


class ModelInfoResponse(BaseModel):
    """Safe public model contract metadata exposed by ``GET /v1/model``."""

    model_config = ConfigDict(extra="forbid")

    model_name: str
    model_version: str
    framework: str
    task: str
    release_id: str
    release_version: str
    export_id: str
    package_id: str
    environment: str
    runtime_backend: str
    runtime_version: str
    inputs: list[FeatureSpec]
    outputs: list[FeatureSpec]
    class_labels: list[str] | None = None


class PredictRequest(BaseModel):
    """Generic tensor or image inference request payload."""

    model_config = ConfigDict(extra="forbid")

    inputs: dict[str, Any] = Field(min_length=1)


class PredictResponse(BaseModel):
    """Inference prediction response with durable persistence status."""

    model_config = ConfigDict(extra="forbid")

    request_id: str
    prediction_id: str | None = None
    deployment_id: str | None = None
    release_id: str
    model_version: str
    outputs: dict[str, list[Any]]
    latency_ms: float = Field(ge=0.0)
    batch_size: int = Field(ge=1)
    recorded: bool


class ErrorResponse(BaseModel):
    """Safe client-facing error response (never exposes tracebacks or secrets)."""

    model_config = ConfigDict(extra="forbid")

    request_id: str
    error_code: str
    message: str
