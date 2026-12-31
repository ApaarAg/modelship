"""Pydantic 2 schemas for model exports, deployment packages, deployments, and predictions."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from modelship.contracts.models import ModelMetadata

ExportValidationStatus = Literal["VALID", "INVALID"]
DeploymentStatus = Literal["PENDING", "DEPLOYING", "ACTIVE", "FAILED", "SUPERSEDED"]
PersistenceMode = Literal["serve_unrecorded", "fail_closed"]
PredictionStatus = Literal["SUCCESS", "ERROR"]


class ExportValidationCheck(BaseModel):
    """Individual check recorded during export validation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    check_id: str = Field(min_length=1)
    status: ExportValidationStatus
    message: str = Field(min_length=1)


class ExportValidationResult(BaseModel):
    """Structural, I/O contract, digest, and numerical parity verification result."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: ExportValidationStatus
    structural_check_passed: bool
    ort_load_passed: bool
    io_contract_passed: bool
    digest_verified: bool
    parity_passed: bool
    atol: float = Field(ge=0.0)
    rtol: float = Field(ge=0.0)
    max_abs_error: float = Field(ge=0.0)
    max_rel_error: float = Field(ge=0.0)
    sample_shapes: dict[str, list[int]] = Field(default_factory=dict)
    verified_at: str = Field(min_length=1)
    checks: list[ExportValidationCheck]
    error: str | None = None


class ExportRecord(BaseModel):
    """Durable typed record for an exported inference artifact (e.g., ONNX)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0.0"] = "1.0.0"
    export_id: str = Field(min_length=1)
    release_id: str = Field(min_length=1)
    release_receipt_sha256: str = Field(min_length=64, max_length=64)
    source_artifact_relative_path: str = Field(min_length=1)
    source_artifact_sha256: str = Field(min_length=64, max_length=64)
    source_framework: str = Field(min_length=1)
    source_architecture: str = Field(min_length=1)
    exported_format: Literal["onnx"] = "onnx"
    exported_relative_path: str = Field(min_length=1)
    exported_sha256: str = Field(min_length=64, max_length=64)
    exported_size_bytes: int = Field(ge=0)
    model_metadata: ModelMetadata
    dynamic_axes: dict[str, dict[int, str]] = Field(default_factory=dict)
    input_shapes: dict[str, list[int]]
    output_shapes: dict[str, list[int]]
    preprocess_spec_sha256: str = Field(min_length=64, max_length=64)
    export_config: dict[str, Any] = Field(default_factory=dict)
    exporter_name: str = Field(min_length=1)
    exporter_version: str = Field(min_length=1)
    framework_version: str = Field(min_length=1)
    onnx_opset_version: int | None = Field(default=None, ge=1)
    exported_at: str = Field(min_length=1)
    validation: ExportValidationResult


class ServingPackageConfig(BaseModel):
    """Explicit runtime configuration bundled inside a deployment package."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    runtime_backend: Literal["onnxruntime-cpu"] = "onnxruntime-cpu"
    intra_op_num_threads: int | None = Field(default=None, ge=1)
    inter_op_num_threads: int | None = Field(default=None, ge=1)
    max_batch_size: int = Field(default=32, ge=1)
    max_request_bytes: int = Field(default=5 * 1024 * 1024, ge=1024)
    default_persistence_mode: PersistenceMode = "serve_unrecorded"


class DeploymentManifest(BaseModel):
    """Immutable manifest pinning every artifact in a self-contained deployment package."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0.0"] = "1.0.0"
    package_version: Literal["1.0.0"] = "1.0.0"
    package_id: str = Field(min_length=1)
    environment: str = Field(min_length=1)
    release_id: str = Field(min_length=1)
    release_version: str = Field(min_length=1)
    release_receipt_sha256: str = Field(min_length=64, max_length=64)
    export_id: str = Field(min_length=1)
    export_receipt_sha256: str = Field(min_length=64, max_length=64)
    promotion_id: str = Field(min_length=1)
    promotion_receipt_sha256: str = Field(min_length=64, max_length=64)
    model_metadata: ModelMetadata
    preprocess_spec_sha256: str = Field(min_length=64, max_length=64)
    model_relative_path: str = "model.onnx"
    model_sha256: str = Field(min_length=64, max_length=64)
    model_size_bytes: int = Field(ge=0)
    preprocess_relative_path: str = "preprocess.json"
    release_receipt_relative_path: str = "release_receipt.json"
    promotion_receipt_relative_path: str = "promotion_receipt.json"
    export_receipt_relative_path: str = "export_receipt.json"
    signature_relative_path: str | None = None
    signature_sha256: str | None = None
    class_to_idx: dict[str, int] = Field(default_factory=dict)
    serving_config: ServingPackageConfig = Field(default_factory=ServingPackageConfig)
    created_at: str = Field(min_length=1)
    software_version: str = Field(min_length=1)


class DeploymentRecord(BaseModel):
    """Operational record describing an actual deployment execution in an environment."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0.0"] = "1.0.0"
    deployment_id: str = Field(min_length=1)
    release_id: str = Field(min_length=1)
    export_id: str = Field(min_length=1)
    promotion_id: str = Field(min_length=1)
    environment: str = Field(min_length=1)
    package_digest_sha256: str = Field(min_length=64, max_length=64)
    runtime_backend: str = Field(min_length=1)
    runtime_version: str = Field(min_length=1)
    status: DeploymentStatus
    previous_deployment_id: str | None = None
    started_at: str = Field(min_length=1)
    completed_at: str | None = None
    failure_reason: str | None = None
    deployment_metadata: dict[str, Any] = Field(default_factory=dict)


class PredictionRecord(BaseModel):
    """Durable operational prediction record (no raw tensors persisted by default)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0.0"] = "1.0.0"
    prediction_id: str = Field(min_length=1)
    deployment_id: str = Field(min_length=1)
    release_id: str = Field(min_length=1)
    model_version: str = Field(min_length=1)
    request_id: str = Field(min_length=1)
    requested_at: str = Field(min_length=1)
    completed_at: str = Field(min_length=1)
    latency_ms: float = Field(ge=0.0)
    status: PredictionStatus
    batch_size: int = Field(ge=1)
    error_category: str | None = None
