"""Typed Pydantic 2 contracts for ModelShip monitoring, drift, labeling, and alerting."""

import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def _reject_boolean_or_nonfinite_label(value: Any) -> Any:
    """Reject Python/JSON booleans before Pydantic int/float coercion and non-finite floats."""
    if isinstance(value, bool):
        raise ValueError("Boolean ground-truth labels are not allowed.")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Ground-truth label float must be finite.")
    if isinstance(value, list):
        for item in value:
            if isinstance(item, bool):
                raise ValueError(
                    "Boolean values are not allowed inside vector ground-truth labels."
                )
            if isinstance(item, float) and not math.isfinite(item):
                raise ValueError("Vector ground-truth labels must contain finite numbers.")
    return value


DriftStatus = Literal["NORMAL", "WARNING", "CRITICAL", "INSUFFICIENT_DATA", "INVALID"]
DriftScope = Literal["INPUT", "PREDICTION"]
PerformanceStatus = Literal["OK", "INSUFFICIENT_DATA", "INVALID"]
AlertSeverity = Literal["WARNING", "CRITICAL"]
AlertStatus = Literal["OPEN", "RESOLVED"]
AlertRuleType = Literal[
    "HIGH_LATENCY",
    "HIGH_ERROR_RATE",
    "DEPLOYMENT_UNAVAILABLE",
    "PERSISTENCE_FAILURE",
    "INPUT_DRIFT",
    "PREDICTION_DRIFT",
    "PERFORMANCE_DEGRADATION",
]
HealthState = Literal["HEALTHY", "WARNING", "CRITICAL", "UNKNOWN"]
NonEmptyStr = str


class NumericFeatureSummary(BaseModel):
    """Privacy-safe bounded aggregate summary of a numeric feature or output vector."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["numeric"] = "numeric"
    feature_name: str = Field(min_length=1)
    sample_count: int = Field(ge=0)
    valid_count: int = Field(ge=0)
    missing_count: int = Field(ge=0)
    non_finite_count: int = Field(ge=0)
    min_value: float | None = None
    max_value: float | None = None
    mean: float | None = None
    std: float | None = None
    quantiles: dict[str, float] = Field(default_factory=dict)
    bin_edges: list[float] = Field(default_factory=list)
    bin_counts: list[int] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_counts_and_bins(self) -> "NumericFeatureSummary":
        if self.valid_count + self.missing_count + self.non_finite_count != self.sample_count:
            raise ValueError(
                "valid_count + missing_count + non_finite_count must equal sample_count."
            )
        if self.bin_edges or self.bin_counts:
            if len(self.bin_edges) < 2 or len(self.bin_counts) != len(self.bin_edges) - 1:
                raise ValueError(
                    "bin_counts length must equal len(bin_edges) - 1 when histograms are present."
                )
            if any(c < 0 for c in self.bin_counts):
                raise ValueError("Histogram bin_counts must be non-negative.")
        return self


class CategoricalFeatureSummary(BaseModel):
    """Privacy-safe bounded aggregate summary of a categorical or discrete feature."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["categorical"] = "categorical"
    feature_name: str = Field(min_length=1)
    sample_count: int = Field(ge=0)
    valid_count: int = Field(ge=0)
    missing_count: int = Field(ge=0)
    counts: dict[str, int] = Field(default_factory=dict)
    overflow_count: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _validate_counts(self) -> "CategoricalFeatureSummary":
        if self.valid_count + self.missing_count != self.sample_count:
            raise ValueError("valid_count + missing_count must equal sample_count.")
        if any(c < 0 for c in self.counts.values()):
            raise ValueError("Category counts must be non-negative.")
        return self


FeatureSummary = NumericFeatureSummary | CategoricalFeatureSummary


class InputBatchSummary(BaseModel):
    """Model-agnostic input distribution summary storing aggregates only (no raw payloads)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0.0"] = "1.0.0"
    adapter_name: str = Field(min_length=1)
    sample_count: int = Field(ge=0)
    features: dict[str, NumericFeatureSummary | CategoricalFeatureSummary] = Field(
        default_factory=dict
    )
    metadata: dict[str, Any] = Field(default_factory=dict)


class PredictionBatchSummary(BaseModel):
    """Model-agnostic output distribution summary across classification/multilabel/regression."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0.0"] = "1.0.0"
    adapter_name: str = Field(min_length=1)
    task: str = Field(min_length=1)
    sample_count: int = Field(ge=0)
    valid_count: int = Field(ge=0)
    missing_count: int = Field(ge=0)
    non_finite_count: int = Field(ge=0)
    predicted_class_counts: dict[str, int] = Field(default_factory=dict)
    probability_summary: NumericFeatureSummary | None = None
    entropy_summary: NumericFeatureSummary | None = None
    numeric_outputs: dict[str, NumericFeatureSummary] = Field(default_factory=dict)
    positive_label_counts: dict[str, int] = Field(default_factory=dict)
    output_is_probabilities: bool | None = None

    @model_validator(mode="after")
    def _validate_totals(self) -> "PredictionBatchSummary":
        if self.valid_count + self.missing_count + self.non_finite_count != self.sample_count:
            raise ValueError(
                "valid_count + missing_count + non_finite_count must equal sample_count."
            )
        return self


class ReferenceProfile(BaseModel):
    """Reference input and prediction distribution baseline bound to a model release/spec."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0.0"] = "1.0.0"
    reference_id: str = Field(min_length=1)
    release_id: str | None = None
    model_name: str = Field(min_length=1)
    model_version: str = Field(min_length=1)
    task: str = Field(min_length=1)
    preprocess_spec_sha256: str | None = None
    input_summary: InputBatchSummary | None = None
    prediction_summary: PredictionBatchSummary | None = None
    class_labels: list[str] | None = None
    created_at: str = Field(min_length=1)
    metadata: dict[str, Any] = Field(default_factory=dict)


class LatencyPercentiles(BaseModel):
    """Bounded latency percentiles computed from recent request timings."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    sample_count: int = Field(ge=0)
    p50_ms: float | None = Field(default=None, ge=0.0)
    p95_ms: float | None = Field(default=None, ge=0.0)
    p99_ms: float | None = Field(default=None, ge=0.0)
    mean_ms: float | None = Field(default=None, ge=0.0)
    min_ms: float | None = Field(default=None, ge=0.0)
    max_ms: float | None = Field(default=None, ge=0.0)


class DeploymentMetricsSummary(BaseModel):
    """Structured snapshot of runtime inference metrics for a deployed model."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0.0"] = "1.0.0"
    deployment_id: str = Field(min_length=1)
    release_id: str = Field(min_length=1)
    environment: str = Field(min_length=1)
    model_version: str = Field(min_length=1)
    task: str = Field(min_length=1)
    total_requests: int = Field(ge=0)
    successful_predictions: int = Field(ge=0)
    failed_predictions: int = Field(ge=0)
    total_items: int = Field(ge=0)
    persistence_failures: int = Field(ge=0)
    persistence_failures_observable: bool = True
    http_errors_by_code: dict[str, int] = Field(default_factory=dict)
    error_rate: float = Field(ge=0.0, le=1.0)
    throughput_rps: float = Field(ge=0.0)
    latency: LatencyPercentiles
    deployment_available: bool
    captured_at: str = Field(min_length=1)


class DriftThresholdConfig(BaseModel):
    """Configurable thresholds and sample-size assumptions for statistical drift detection."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    min_samples: int = Field(default=30, ge=2)
    psi_bins: int = Field(default=10, ge=2, le=50)
    psi_warning: float = Field(default=0.1, gt=0.0)
    psi_critical: float = Field(default=0.25, gt=0.0)
    ks_alpha_warning: float = Field(default=0.05, gt=0.0, le=1.0)
    ks_alpha_critical: float = Field(default=0.01, gt=0.0, le=1.0)
    chi2_alpha_warning: float = Field(default=0.05, gt=0.0, le=1.0)
    chi2_alpha_critical: float = Field(default=0.01, gt=0.0, le=1.0)
    max_missing_rate_warning: float = Field(default=0.05, ge=0.0, le=1.0)
    max_missing_rate_critical: float = Field(default=0.2, ge=0.0, le=1.0)
    max_non_finite_rate_critical: float = Field(default=0.0, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _validate_order(self) -> "DriftThresholdConfig":
        if self.psi_critical < self.psi_warning:
            raise ValueError("psi_critical must be >= psi_warning.")
        if self.ks_alpha_critical > self.ks_alpha_warning:
            raise ValueError("ks_alpha_critical must be <= ks_alpha_warning.")
        if self.chi2_alpha_critical > self.chi2_alpha_warning:
            raise ValueError("chi2_alpha_critical must be <= chi2_alpha_warning.")
        if self.max_missing_rate_critical < self.max_missing_rate_warning:
            raise ValueError("max_missing_rate_critical must be >= max_missing_rate_warning.")
        return self


class FeatureDriftResult(BaseModel):
    """Structured per-feature or per-output statistical drift verdict."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    feature_name: str = Field(min_length=1)
    feature_kind: Literal["numeric", "categorical", "prediction"]
    method: str = Field(min_length=1)
    status: DriftStatus
    sample_count: int = Field(ge=0)
    reference_count: int = Field(ge=0)
    psi: float | None = Field(default=None, ge=0.0)
    statistic: float | None = Field(default=None, ge=0.0)
    p_value: float | None = Field(default=None, ge=0.0, le=1.0)
    missing_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    non_finite_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    assumptions_met: bool = True
    warnings: list[str] = Field(default_factory=list)
    message: str = Field(min_length=1)


class DriftEvaluationResult(BaseModel):
    """Aggregated drift evaluation across input features or model predictions."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0.0"] = "1.0.0"
    evaluation_id: str = Field(min_length=1)
    scope: DriftScope
    deployment_id: str = Field(min_length=1)
    release_id: str = Field(min_length=1)
    reference_id: str = Field(min_length=1)
    status: DriftStatus
    sample_count: int = Field(ge=0)
    reference_sample_count: int = Field(ge=0)
    max_psi: float | None = Field(default=None, ge=0.0)
    min_p_value: float | None = Field(default=None, ge=0.0, le=1.0)
    feature_results: list[FeatureDriftResult]
    evaluated_at: str = Field(min_length=1)
    message: str = Field(min_length=1)
    assumptions_note: str = Field(min_length=1)


class PredictionOutcomeItem(BaseModel):
    """Compact privacy-safe model prediction output linked to a persisted prediction_id."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    sample_index: int = Field(default=0, ge=0)
    task: str = Field(min_length=1)
    predicted_value: int | float | str | list[int] | list[float]
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)


class GroundTruthLabelInput(BaseModel):
    """Delayed ground-truth label payload referencing a previously recorded prediction."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    prediction_id: str = Field(min_length=1)
    sample_index: int = Field(default=0, ge=0)
    true_label: int | float | str | list[int] | list[float]
    label_source: str = Field(default="manual", min_length=1)
    label_metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("true_label", mode="before")
    @classmethod
    def _validate_true_label_before(cls, value: Any) -> Any:
        return _reject_boolean_or_nonfinite_label(value)


class GroundTruthLabelRecord(BaseModel):
    """Persisted delayed ground-truth label record."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0.0"] = "1.0.0"
    label_id: str = Field(min_length=1)
    prediction_id: str = Field(min_length=1)
    sample_index: int = Field(default=0, ge=0)
    deployment_id: str = Field(min_length=1)
    release_id: str = Field(min_length=1)
    task: str = Field(min_length=1)
    true_label: int | float | str | list[int] | list[float]
    label_source: str = Field(min_length=1)
    label_metadata: dict[str, Any] = Field(default_factory=dict)
    recorded_at: str = Field(min_length=1)

    @field_validator("true_label", mode="before")
    @classmethod
    def _validate_true_label_before(cls, value: Any) -> Any:
        return _reject_boolean_or_nonfinite_label(value)


class PerformanceEvaluationResult(BaseModel):
    """Delayed ground-truth evaluation result across classification/regression/custom tasks."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0.0"] = "1.0.0"
    perf_eval_id: str = Field(min_length=1)
    deployment_id: str = Field(min_length=1)
    release_id: str = Field(min_length=1)
    task: str = Field(min_length=1)
    status: PerformanceStatus
    labeled_count: int = Field(ge=0)
    matched_prediction_count: int = Field(ge=0)
    invalid_count: int = Field(default=0, ge=0)
    min_samples_required: int = Field(ge=1)
    metrics: dict[str, float | int | bool | None] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    window_start: str | None = None
    window_end: str | None = None
    evaluated_at: str = Field(min_length=1)
    message: str = Field(min_length=1)


class AlertThresholdConfig(BaseModel):
    """Configurable alert rules without automatic rollback or state mutation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    latency_p95_warning_ms: float | None = Field(default=250.0, gt=0.0)
    latency_p95_critical_ms: float | None = Field(default=1000.0, gt=0.0)
    latency_p99_warning_ms: float | None = Field(default=500.0, gt=0.0)
    latency_p99_critical_ms: float | None = Field(default=2000.0, gt=0.0)
    error_rate_warning: float | None = Field(default=0.02, ge=0.0, le=1.0)
    error_rate_critical: float | None = Field(default=0.10, ge=0.0, le=1.0)
    min_error_rate_samples: int = Field(default=10, ge=1)
    persistence_failure_warning_count: int | None = Field(default=1, ge=1)
    persistence_failure_critical_count: int | None = Field(default=5, ge=1)
    min_classification_accuracy_warning: float | None = Field(default=0.70, ge=0.0, le=1.0)
    min_classification_accuracy_critical: float | None = Field(default=0.55, ge=0.0, le=1.0)
    min_classification_f1_warning: float | None = Field(default=0.65, ge=0.0, le=1.0)
    min_classification_f1_critical: float | None = Field(default=0.50, ge=0.0, le=1.0)
    max_regression_mae_warning: float | None = Field(default=None, ge=0.0)
    max_regression_mae_critical: float | None = Field(default=None, ge=0.0)
    max_regression_rmse_warning: float | None = Field(default=None, ge=0.0)
    max_regression_rmse_critical: float | None = Field(default=None, ge=0.0)

    @model_validator(mode="after")
    def _validate_threshold_pairs(self) -> "AlertThresholdConfig":
        upper_pairs = [
            (
                "latency_p95_warning_ms",
                self.latency_p95_warning_ms,
                "latency_p95_critical_ms",
                self.latency_p95_critical_ms,
            ),
            (
                "latency_p99_warning_ms",
                self.latency_p99_warning_ms,
                "latency_p99_critical_ms",
                self.latency_p99_critical_ms,
            ),
            (
                "error_rate_warning",
                self.error_rate_warning,
                "error_rate_critical",
                self.error_rate_critical,
            ),
            (
                "persistence_failure_warning_count",
                self.persistence_failure_warning_count,
                "persistence_failure_critical_count",
                self.persistence_failure_critical_count,
            ),
            (
                "max_regression_mae_warning",
                self.max_regression_mae_warning,
                "max_regression_mae_critical",
                self.max_regression_mae_critical,
            ),
            (
                "max_regression_rmse_warning",
                self.max_regression_rmse_warning,
                "max_regression_rmse_critical",
                self.max_regression_rmse_critical,
            ),
        ]
        for w_name, w_val, c_name, c_val in upper_pairs:
            if w_val is not None and c_val is not None and c_val < w_val:
                raise ValueError(f"{c_name} ({c_val}) must be >= {w_name} ({w_val}).")

        lower_pairs = [
            (
                "min_classification_accuracy_warning",
                self.min_classification_accuracy_warning,
                "min_classification_accuracy_critical",
                self.min_classification_accuracy_critical,
            ),
            (
                "min_classification_f1_warning",
                self.min_classification_f1_warning,
                "min_classification_f1_critical",
                self.min_classification_f1_critical,
            ),
        ]
        for w_name, w_val, c_name, c_val in lower_pairs:
            if w_val is not None and c_val is not None and c_val > w_val:
                raise ValueError(f"{c_name} ({c_val}) must be <= {w_name} ({w_val}).")
        return self


class AlertRecord(BaseModel):
    """Durable deduplicated alert record with operational explanation and resolution tracking."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0.0"] = "1.0.0"
    alert_id: str = Field(min_length=1)
    dedupe_key: str = Field(min_length=1)
    deployment_id: str = Field(min_length=1)
    environment: str = Field(min_length=1)
    release_id: str = Field(min_length=1)
    rule_type: AlertRuleType
    severity: AlertSeverity
    status: AlertStatus
    title: str = Field(min_length=1)
    explanation: str = Field(min_length=1)
    recommendation: str = Field(min_length=1)
    metric_name: str = Field(min_length=1)
    metric_value: float | None = None
    threshold_value: float | None = None
    context: dict[str, Any] = Field(default_factory=dict)
    triggered_at: str = Field(min_length=1)
    last_seen_at: str = Field(min_length=1)
    occurrence_count: int = Field(ge=1)
    resolved_at: str | None = None
    resolution_note: str | None = None


class MonitoringSnapshotRecord(BaseModel):
    """Point-in-time operational snapshot combining metrics and bounded feature/output summaries."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0.0"] = "1.0.0"
    snapshot_id: str = Field(min_length=1)
    deployment_id: str = Field(min_length=1)
    release_id: str = Field(min_length=1)
    environment: str = Field(min_length=1)
    captured_at: str = Field(min_length=1)
    metrics: DeploymentMetricsSummary
    input_summary: InputBatchSummary | None = None
    prediction_summary: PredictionBatchSummary | None = None


class MonitoringReport(BaseModel):
    """Unified monitoring report with non-binding operational recommendations."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0.0"] = "1.0.0"
    report_id: str = Field(min_length=1)
    generated_at: str = Field(min_length=1)
    deployment_id: str = Field(min_length=1)
    release_id: str = Field(min_length=1)
    environment: str = Field(min_length=1)
    overall_health: HealthState
    metrics: DeploymentMetricsSummary | None = None
    input_drift: DriftEvaluationResult | None = None
    prediction_drift: DriftEvaluationResult | None = None
    performance: PerformanceEvaluationResult | None = None
    open_alerts: list[AlertRecord] = Field(default_factory=list)
    resolved_alerts: list[AlertRecord] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
