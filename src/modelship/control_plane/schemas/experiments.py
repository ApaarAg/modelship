"""Pydantic schemas for Control Plane experiment, run, and model endpoints."""

from typing import Any

from pydantic import BaseModel, ConfigDict


class ExperimentSummaryItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    experiment_id: str
    experiment_name: str
    run_count: int
    latest_run_at: str | None = None


class ExperimentRunItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str
    experiment_name: str
    model_id: str
    architecture: str
    status: str
    mlflow_run_id: str | None = None
    checkpoint_sha256: str | None = None
    artifact_uri: str
    hyperparameters: dict[str, Any]
    metrics: dict[str, Any]
    duration_seconds: float | None = None
    created_at: str


class ExperimentDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    experiment_id: str
    experiment_name: str
    run_count: int
    latest_run_at: str | None = None
    recent_runs: list[ExperimentRunItem]


class RunMetricsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str
    experiment_name: str
    architecture: str
    metrics: dict[str, Any]
    hyperparameters: dict[str, Any]


class RunArtifactItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    relative_path: str
    artifact_uri: str
    size_bytes: int
    sha256: str


class RunArtifactsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str
    artifact_uri: str
    items: list[RunArtifactItem]


class ModelItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_id: str
    name: str
    framework: str
    task: str
    latest_version: str
    description: str | None = None
    created_at: str
    updated_at: str


class ModelDetailResponse(ModelItem):
    recent_runs: list[ExperimentRunItem]
