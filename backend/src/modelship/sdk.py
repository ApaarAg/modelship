"""Public Python SDK for ModelShip candidate packaging, verification, and quality gates."""

from pathlib import Path
from typing import Any

import torch
import torch.nn as nn
from torch.utils.data import Dataset

from modelship.candidate.models import GateReport, QualityDecision, VerificationReport
from modelship.candidate.packager import create_candidate, create_candidate_from_run
from modelship.candidate.verifier import verify_candidate
from modelship.contracts import PreprocessSpec
from modelship.deploy import (
    DeploymentManifest,
    DeploymentRecord,
    ExportRecord,
    ExportValidationResult,
    ONNXExporter,
    PredictionRecord,
    ServingPackageConfig,
    create_deployment_package,
    list_exports,
    load_export_record,
    verify_deployment_package,
    verify_onnx_export,
)
from modelship.deploy.manager import (
    deploy_start,
    get_active_deployment_for_env,
    get_deployment_status,
    list_deployments_for_env,
    list_prediction_records,
    migrate_deploy_database,
    stop_local_deployment,
)
from modelship.gates.config import QualityGateConfig
from modelship.gates.evaluator import TaskEvaluator
from modelship.gates.runner import evaluate_candidate_gate, read_candidate_reports
from modelship.monitor import (
    AlertRecord,
    AlertThresholdConfig,
    DeploymentMetricsSummary,
    DriftEvaluationResult,
    DriftThresholdConfig,
    GroundTruthLabelInput,
    GroundTruthLabelRecord,
    InputSummaryAdapter,
    MonitoringAdapterRegistry,
    MonitoringReport,
    OutputSummaryAdapter,
    PerformanceEvaluationAdapter,
    PerformanceEvaluationResult,
    ReferenceProfile,
    build_default_registry,
    build_reference_profile,
    compute_db_metrics_summary,
    create_monitoring_report,
    evaluate_alert_rules_stateless,
    evaluate_and_persist_alerts,
    evaluate_deployment_performance,
    evaluate_input_drift,
    evaluate_pairs_direct,
    evaluate_prediction_drift,
    fetch_live_monitoring_status,
    fetch_live_prometheus_metrics,
    ingest_ground_truth_labels,
    list_monitoring_alerts,
    load_reference_profile,
    resolve_monitoring_alert,
    save_reference_profile,
)
from modelship.receipts import (
    AttestationEvidence,
    AttestationPolicy,
    AuthorizationPolicy,
    KeyMetadata,
    PromotionAuthorization,
    ReceiptVerificationResult,
    ReleaseReceipt,
    ReleaseRecord,
    RollbackAuthorization,
    SignatureEnvelope,
    TrustPolicy,
    activate_release,
    authorize_promotion,
    authorize_rollback,
    create_release,
    generate_signing_keypair,
    get_active_release,
    list_keys,
    list_releases,
    load_release,
    load_release_receipt,
    load_rollback_authorization,
    load_trust_policy,
    revoke_release,
    set_key_status,
    sign_receipt,
    trust_public_key,
    verify_receipt_signature,
    verify_release,
    verify_release_receipt,
)
from modelship.train.model import DeviceOption


def evaluate_candidate(
    candidate_dir: Path | str,
    *,
    gate_config: QualityGateConfig | None = None,
    gate_manifest_path: Path | str | None = None,
    data_dir: Path | str | None = None,
    device: DeviceOption = "auto",
    batch_size: int = 32,
    num_workers: int = 0,
    model: nn.Module | None = None,
    dataset: Dataset[tuple[torch.Tensor, int]] | None = None,
    class_names: list[str] | None = None,
    preprocess_spec: PreprocessSpec | None = None,
    task_evaluator: TaskEvaluator | None = None,
    measure_latency: bool = False,
) -> tuple[GateReport, QualityDecision]:
    """Verify and evaluate a packaged candidate against the independent gate dataset."""
    return evaluate_candidate_gate(
        candidate_dir,
        gate_config=gate_config,
        gate_manifest_path=gate_manifest_path,
        data_dir=data_dir,
        device=device,
        batch_size=batch_size,
        num_workers=num_workers,
        model=model,
        dataset=dataset,
        class_names=class_names,
        preprocess_spec=preprocess_spec,
        task_evaluator=task_evaluator,
        measure_latency=measure_latency,
    )


def run_quality_gate(
    candidate_dir: Path | str,
    *,
    gate_config: QualityGateConfig,
    gate_manifest_path: Path | str | None = None,
    data_dir: Path | str | None = None,
    device: DeviceOption = "auto",
    batch_size: int = 32,
    num_workers: int = 0,
    model: nn.Module | None = None,
    dataset: Dataset[tuple[torch.Tensor, int]] | None = None,
    class_names: list[str] | None = None,
    preprocess_spec: PreprocessSpec | None = None,
    task_evaluator: TaskEvaluator | None = None,
    measure_latency: bool = False,
) -> QualityDecision:
    """Run candidate verification and quality gates, returning the final ``QualityDecision``."""
    _, decision = evaluate_candidate_gate(
        candidate_dir,
        gate_config=gate_config,
        gate_manifest_path=gate_manifest_path,
        data_dir=data_dir,
        device=device,
        batch_size=batch_size,
        num_workers=num_workers,
        model=model,
        dataset=dataset,
        class_names=class_names,
        preprocess_spec=preprocess_spec,
        task_evaluator=task_evaluator,
        measure_latency=measure_latency,
    )
    return decision


def get_monitoring_metrics(
    *,
    deployment_id: str | None = None,
    service_url: str | None = None,
    monitoring_auth_token: str | None = None,
    database_url: str | None = None,
) -> DeploymentMetricsSummary:
    """Return ``DeploymentMetricsSummary`` from a running serving API or durable DB records."""
    if service_url is not None:
        payload = fetch_live_monitoring_status(service_url, auth_token=monitoring_auth_token)
        return DeploymentMetricsSummary.model_validate(payload["metrics"])
    if deployment_id is not None:
        return compute_db_metrics_summary(deployment_id, database_url=database_url)
    raise ValueError("Provide either 'deployment_id' or 'service_url' to get_monitoring_metrics.")


__all__ = [
    "AlertRecord",
    "AlertThresholdConfig",
    "AttestationEvidence",
    "AttestationPolicy",
    "AuthorizationPolicy",
    "DeploymentManifest",
    "DeploymentMetricsSummary",
    "DeploymentRecord",
    "DriftEvaluationResult",
    "DriftThresholdConfig",
    "ExportRecord",
    "ExportValidationResult",
    "GateReport",
    "GroundTruthLabelInput",
    "GroundTruthLabelRecord",
    "InputSummaryAdapter",
    "KeyMetadata",
    "MonitoringAdapterRegistry",
    "MonitoringReport",
    "ONNXExporter",
    "OutputSummaryAdapter",
    "PerformanceEvaluationAdapter",
    "PerformanceEvaluationResult",
    "PredictionRecord",
    "PromotionAuthorization",
    "QualityDecision",
    "QualityGateConfig",
    "ReceiptVerificationResult",
    "ReferenceProfile",
    "ReleaseReceipt",
    "ReleaseRecord",
    "RollbackAuthorization",
    "ServingPackageConfig",
    "SignatureEnvelope",
    "TrustPolicy",
    "VerificationReport",
    "activate_release",
    "authorize_promotion",
    "authorize_rollback",
    "build_default_registry",
    "build_reference_profile",
    "create_candidate",
    "create_candidate_from_run",
    "create_deployment_package",
    "create_monitoring_report",
    "create_release",
    "deploy_start",
    "evaluate_alert_rules_stateless",
    "evaluate_and_persist_alerts",
    "evaluate_candidate",
    "evaluate_deployment_performance",
    "evaluate_input_drift",
    "evaluate_pairs_direct",
    "evaluate_prediction_drift",
    "fetch_live_monitoring_status",
    "fetch_live_prometheus_metrics",
    "generate_signing_keypair",
    "get_active_deployment_for_env",
    "get_active_release",
    "get_deployment_status",
    "get_monitoring_metrics",
    "ingest_ground_truth_labels",
    "list_deployments_for_env",
    "list_exports",
    "list_keys",
    "list_monitoring_alerts",
    "list_prediction_records",
    "list_releases",
    "load_export_record",
    "load_reference_profile",
    "load_release",
    "load_release_receipt",
    "load_rollback_authorization",
    "load_trust_policy",
    "migrate_deploy_database",
    "read_candidate_reports",
    "resolve_monitoring_alert",
    "revoke_release",
    "run_quality_gate",
    "save_reference_profile",
    "set_key_status",
    "sign_receipt",
    "stop_local_deployment",
    "trust_public_key",
    "verify_candidate",
    "verify_deployment_package",
    "verify_onnx_export",
    "verify_receipt_signature",
    "verify_release",
    "verify_release_receipt",
]


def __getattr__(name: str) -> Any:  # pragma: no cover
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
