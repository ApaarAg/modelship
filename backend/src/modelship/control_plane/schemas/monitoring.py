"""Pydantic schemas for Control Plane monitoring, drift, delayed labels, and alerts."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from modelship.monitor.models import (
    AlertThresholdConfig,
    DriftThresholdConfig,
    GroundTruthLabelInput,
    InputBatchSummary,
    PredictionBatchSummary,
    ReferenceProfile,
)


class IngestLabelsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    labels: list[GroundTruthLabelInput] = Field(..., min_length=1, max_length=500)
    skip_duplicates: bool = False


class IngestLabelsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ingested_count: int
    labels: list[dict[str, Any]]


class EvaluateDriftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deployment_id: str = Field(..., min_length=1, max_length=128)
    scope: Literal["input", "prediction", "both"] = "both"
    reference_profile: ReferenceProfile
    current_input: InputBatchSummary | None = None
    current_prediction: PredictionBatchSummary | None = None
    drift_thresholds: DriftThresholdConfig | None = None
    evaluate_alerts: bool = True
    alert_thresholds: AlertThresholdConfig | None = None


class EvaluateDriftResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deployment_id: str
    input_drift: dict[str, Any] | None = None
    prediction_drift: dict[str, Any] | None = None
    alerts_evaluated: list[dict[str, Any]] = Field(default_factory=list)


class EvaluatePerformanceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deployment_id: str = Field(..., min_length=1, max_length=128)
    task: str | None = None
    min_samples: int = Field(default=1, ge=1)
    class_labels: list[str] | None = None
    evaluate_alerts: bool = True
    alert_thresholds: AlertThresholdConfig | None = None


class EvaluatePerformanceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deployment_id: str
    performance: dict[str, Any]
    alerts_evaluated: list[dict[str, Any]] = Field(default_factory=list)


class ResolveAlertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str = Field(default="Resolved by operator.", min_length=1, max_length=500)


class MonitoringStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environment: str
    overall_health: str
    active_deployment: dict[str, Any] | None = None
    metrics_summary: dict[str, Any] | None = None
    latest_input_drift: dict[str, Any] | None = None
    latest_prediction_drift: dict[str, Any] | None = None
    latest_performance: dict[str, Any] | None = None
    open_alert_count: int
    open_alerts: list[dict[str, Any]]
