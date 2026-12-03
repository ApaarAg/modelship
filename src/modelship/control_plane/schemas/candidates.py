"""Pydantic schemas for Control Plane candidate packaging, verification, gates, and jobs."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from modelship.gates.config import QualityGateConfig


class CreateCandidateRequest(BaseModel):
    """Create and register an immutable candidate package from an existing training run."""

    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(..., min_length=1, max_length=128)
    candidate_id: str | None = Field(default=None, min_length=1, max_length=128)
    model_version: str | None = Field(default=None, min_length=1, max_length=64)
    checkpoint_which: Literal["best", "latest"] = "best"
    model_metadata: dict[str, Any] | None = None
    dataset_metadata: dict[str, Any] | None = None
    preprocess_spec: dict[str, Any] | None = None


class EvaluateGateRequest(BaseModel):
    """Evaluate a candidate against independent quality gate thresholds."""

    model_config = ConfigDict(extra="forbid")

    gate_config: QualityGateConfig | None = None
    device: Literal["auto", "cpu", "cuda"] = "auto"
    batch_size: int = Field(default=32, ge=1, le=512)
    num_workers: int = Field(default=0, ge=0, le=16)
    measure_latency: bool = False
    async_mode: bool = True


class CandidateItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: str
    model_id: str
    run_id: str | None = None
    model_version: str
    architecture: str
    framework: str
    checkpoint_sha256: str
    manifest_sha256: str
    artifact_uri: str
    verification_passed: bool | None = None
    gate_decision: str
    verification_payload: dict[str, Any] | None = None
    gate_report_payload: dict[str, Any] | None = None
    model_metadata_payload: dict[str, Any]
    created_at: str
    updated_at: str


class CandidateVerificationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: str
    artifact_uri: str
    verification_passed: bool | None = None
    report: dict[str, Any] | None = None


class CandidateGateReportResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: str
    artifact_uri: str
    gate_decision: str
    report: dict[str, Any] | None = None


class JobResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_id: str
    job_type: str
    resource_id: str
    status: str
    actor_id: str
    result_payload: dict[str, Any] | None = None
    error_message: str | None = None
    created_at: str
    started_at: str | None = None
    completed_at: str | None = None
