"""Pydantic schemas for Control Plane deployment management and prediction history."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class CreateDeploymentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    package_id: str = Field(..., min_length=1, max_length=128)
    environment: Literal["staging", "production"] = "staging"
    deployment_id: str | None = Field(default=None, min_length=1, max_length=128)
    mode: Literal["local-uvicorn", "docker-compose"] = "local-uvicorn"
    host: str = Field(default="127.0.0.1", min_length=1, max_length=128)
    port: int = Field(default=8000, ge=1, le=65535)
    persistence_mode: Literal[
        "serve_unrecorded",
        "serve_persist_best_effort",
        "serve_persist_strict",
        "serve_with_outcomes",
    ] = "serve_with_outcomes"


class DeploymentItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = "1.0.0"
    deployment_id: str
    release_id: str
    export_id: str
    promotion_id: str
    environment: str
    package_digest_sha256: str
    runtime_backend: str
    runtime_version: str
    status: str
    previous_deployment_id: str | None = None
    started_at: str
    completed_at: str | None = None
    failure_reason: str | None = None
    deployment_metadata: dict[str, Any]


class DeploymentStopResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deployment_id: str
    stopped: bool
    status: str
    mode: str | None = None


class PredictionItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prediction_id: str
    deployment_id: str
    release_id: str
    model_version: str
    request_id: str
    requested_at: str
    completed_at: str
    latency_ms: float
    status: str
    batch_size: int
    error_category: str | None = None
