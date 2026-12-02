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
from modelship.gates.config import QualityGateConfig
from modelship.gates.evaluator import TaskEvaluator
from modelship.gates.runner import evaluate_candidate_gate, read_candidate_reports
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


__all__ = [
    "AttestationEvidence",
    "AttestationPolicy",
    "AuthorizationPolicy",
    "GateReport",
    "KeyMetadata",
    "PromotionAuthorization",
    "QualityDecision",
    "QualityGateConfig",
    "ReceiptVerificationResult",
    "ReleaseReceipt",
    "ReleaseRecord",
    "RollbackAuthorization",
    "SignatureEnvelope",
    "TrustPolicy",
    "VerificationReport",
    "activate_release",
    "authorize_promotion",
    "authorize_rollback",
    "create_candidate",
    "create_candidate_from_run",
    "create_release",
    "evaluate_candidate",
    "generate_signing_keypair",
    "get_active_release",
    "list_keys",
    "list_releases",
    "load_release",
    "load_release_receipt",
    "load_rollback_authorization",
    "load_trust_policy",
    "read_candidate_reports",
    "revoke_release",
    "run_quality_gate",
    "set_key_status",
    "sign_receipt",
    "trust_public_key",
    "verify_candidate",
    "verify_receipt_signature",
    "verify_release",
    "verify_release_receipt",
]


def __getattr__(name: str) -> Any:  # pragma: no cover
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
