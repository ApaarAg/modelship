"""Gate evaluation runner connecting verification, preprocessing, and quality gates."""

import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import torch
import torch.nn as nn
from torch.utils.data import DataLoader, Dataset

from modelship.candidate.manifest import load_manifest
from modelship.candidate.models import (
    CandidateRecord,
    GateDecisionStatus,
    GateIntegrityRecord,
    GateReport,
    QualityDecision,
    VerificationReport,
)
from modelship.candidate.verifier import verify_candidate
from modelship.config import load_config
from modelship.contracts import CandidateManifest, PreprocessSpec
from modelship.exceptions import ModelShipError, QualityGateError
from modelship.gates.config import QualityGateConfig
from modelship.gates.evaluator import (
    ClassificationTaskEvaluator,
    TaskEvaluator,
    evaluate_thresholds,
)
from modelship.hashing import hash_file
from modelship.preprocess.transforms import build_eval_transforms
from modelship.train.architectures import SUPPORTED_ARCHITECTURES, build_architecture
from modelship.train.checkpoint import load_checkpoint_safetensors
from modelship.train.dataset import PetsManifestDataset, load_split_samples
from modelship.train.model import DeviceOption, resolve_device
from modelship.train.reproducibility import set_seed
from modelship.version import __version__


def _check_preprocessing_consistency(
    manifest: CandidateManifest,
    *,
    explicit_spec: PreprocessSpec | None,
    uses_builtin_pets_loader: bool,
) -> None:
    """Verify preprocessing consistency between candidate manifest and gate evaluation."""
    if explicit_spec is not None:
        if explicit_spec.to_canonical_json() != manifest.preprocess.to_canonical_json():
            raise QualityGateError(
                "Preprocessing specification mismatch between candidate and gate evaluation.",
                details={
                    "candidate_pipeline": manifest.preprocess.pipeline_name,
                    "evaluation_pipeline": explicit_spec.pipeline_name,
                },
            )
        return

    if uses_builtin_pets_loader:
        steps_by_name = {step.name: step for step in manifest.preprocess.steps}
        resize_step = steps_by_name.get("resize_shorter_side")
        crop_step = steps_by_name.get("center_crop")
        norm_step = steps_by_name.get("imagenet_normalize")
        if (
            not resize_step
            or resize_step.params.get("shorter_side") != 256
            or not crop_step
            or crop_step.params.get("width") != 224
            or crop_step.params.get("height") != 224
            or not norm_step
            or norm_step.params.get("preset") != "IMAGENET1K_V1"
        ):
            raise QualityGateError(
                "Candidate preprocessing specification is incompatible with "
                "built-in Pets gate evaluation transforms (expected 256->224 ImageNet).",
                details={"pipeline_name": manifest.preprocess.pipeline_name},
            )


def _measure_inference_latency_ms(
    *,
    model: nn.Module,
    input_shape: list[int],
    device: torch.device,
    warmup_runs: int = 3,
    timed_runs: int = 10,
) -> float:
    """Measure single-sample inference latency in milliseconds."""
    concrete_shape = [1 if dim <= 0 else dim for dim in input_shape]
    sample = torch.zeros(concrete_shape, dtype=torch.float32, device=device)
    model.eval()
    with torch.no_grad():
        for _ in range(warmup_runs):
            _ = model(sample)
        if device.type == "cuda":
            torch.cuda.synchronize()
        start = time.perf_counter()
        for _ in range(timed_runs):
            _ = model(sample)
        if device.type == "cuda":
            torch.cuda.synchronize()
        elapsed_ms = (time.perf_counter() - start) * 1000.0
    return elapsed_ms / timed_runs


def _write_gate_outputs(
    candidate_dir: Path,
    gate_report: GateReport,
    decision: QualityDecision,
) -> None:
    gate_path = candidate_dir / "gate_report.json"
    dec_path = candidate_dir / "quality_decision.json"
    gate_path.write_text(
        json.dumps(gate_report.model_dump(mode="python"), indent=2, sort_keys=True),
        encoding="utf-8",
    )
    dec_path.write_text(
        json.dumps(decision.model_dump(mode="python"), indent=2, sort_keys=True),
        encoding="utf-8",
    )
    gate_sha = hash_file(gate_path)
    dec_sha = hash_file(dec_path)
    integrity_digest = GateIntegrityRecord.compute_digest(
        candidate_id=gate_report.candidate_id,
        candidate_manifest_sha256=gate_report.candidate_manifest_sha256,
        checkpoint_sha256=gate_report.checkpoint_sha256,
        gate_manifest_sha256=gate_report.gate_manifest_sha256,
        gate_report_sha256=gate_sha,
        quality_decision_sha256=dec_sha,
    )
    integrity = GateIntegrityRecord(
        candidate_id=gate_report.candidate_id,
        candidate_manifest_sha256=gate_report.candidate_manifest_sha256,
        checkpoint_sha256=gate_report.checkpoint_sha256,
        gate_manifest_sha256=gate_report.gate_manifest_sha256,
        gate_report_sha256=gate_sha,
        quality_decision_sha256=dec_sha,
        integrity_sha256=integrity_digest,
    )
    (candidate_dir / "gate_integrity.json").write_text(
        json.dumps(integrity.model_dump(mode="python"), indent=2, sort_keys=True),
        encoding="utf-8",
    )


def _build_builtin_model(
    record: CandidateRecord,
    manifest: CandidateManifest,
    class_count: int,
) -> nn.Module:
    if record.architecture not in SUPPORTED_ARCHITECTURES:
        raise QualityGateError(
            f"Architecture {record.architecture!r} is not a built-in ModelShip architecture. "
            "Pass your custom nn.Module instance via the Python SDK 'model=' parameter "
            "instead of executing untrusted code from manifests.",
            details={"architecture": record.architecture},
        )
    tc = record.training_config
    io_inputs = manifest.model.io_spec.inputs[0].shape
    in_channels = io_inputs[1] if len(io_inputs) == 4 and io_inputs[1] > 0 else 3
    return build_architecture(
        record.architecture,  # type: ignore[arg-type]
        num_classes=class_count,
        in_channels=int(tc.get("in_channels", in_channels)),
        pretrained=False,
        base_channels=int(tc.get("base_channels", 32)),
        num_blocks=int(tc.get("num_blocks", 3)),
        stage_channels=tc.get("stage_channels"),
        blocks_per_stage=int(tc.get("blocks_per_stage", 2)),
        norm=tc.get("norm", "batchnorm"),
        activation=tc.get("activation", "relu"),
        pool_type=tc.get("pool_type", "max"),
        dropout=float(tc.get("dropout", 0.2)),
    )


def evaluate_candidate_gate(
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
    """Verify a candidate, evaluate it on the gate dataset, and write durable decisions."""
    root = Path(candidate_dir)
    active_gate_config = gate_config or QualityGateConfig()
    evaluator = task_evaluator or ClassificationTaskEvaluator()
    now = datetime.now(tz=UTC).isoformat()

    verification_report = verify_candidate(root, write_report=True)
    if not verification_report.passed:
        failed_msgs = [c.message for c in verification_report.checks if c.status == "FAIL"]
        error_msg = "Candidate verification failed: " + "; ".join(failed_msgs[:3])
        if root.is_dir():
            gate_report = GateReport(
                candidate_id=verification_report.candidate_id or root.name,
                candidate_manifest_sha256="0" * 64,
                checkpoint_sha256="0" * 64,
                gate_manifest_sha256=None,
                task=evaluator.task_name,
                sample_count=0,
                evaluated_at=now,
                software_version=__version__,
                evaluation_config={"device": device, "batch_size": batch_size},
                metrics={},
                thresholds=active_gate_config.to_thresholds_dict(),
                checks=[],
                decision="INCOMPLETE",
                error=error_msg,
            )
            decision = QualityDecision(
                candidate_id=verification_report.candidate_id or root.name,
                decision="FAIL",
                verification_passed=False,
                gate_decision="INCOMPLETE",
                checkpoint_sha256="0" * 64,
                gate_manifest_sha256=None,
                decided_at=now,
                software_version=__version__,
                summary=error_msg,
                reasons=failed_msgs,
            )
            _write_gate_outputs(root, gate_report, decision)
            return gate_report, decision
        raise QualityGateError(error_msg, details={"candidate_dir": str(root)})

    manifest_path = root / "manifest.json"
    manifest = load_manifest(manifest_path)
    manifest_sha256 = hash_file(manifest_path)
    record = CandidateRecord.model_validate_json((root / "candidate.json").read_text("utf-8"))

    # Check preprocessing consistency before evaluating
    try:
        _check_preprocessing_consistency(
            manifest,
            explicit_spec=preprocess_spec,
            uses_builtin_pets_loader=(dataset is None),
        )
    except QualityGateError as exc:
        checks, _ = evaluate_thresholds({}, active_gate_config, evaluation_error=exc.message)
        gate_report = GateReport(
            candidate_id=manifest.candidate_id,
            candidate_manifest_sha256=manifest_sha256,
            checkpoint_sha256=manifest.checkpoint.sha256,
            gate_manifest_sha256=None,
            task=evaluator.task_name,
            sample_count=0,
            evaluated_at=now,
            software_version=__version__,
            evaluation_config={"device": device, "batch_size": batch_size},
            metrics={},
            thresholds=active_gate_config.to_thresholds_dict(),
            checks=checks,
            decision="FAIL",
            error=exc.message,
        )
        decision = QualityDecision(
            candidate_id=manifest.candidate_id,
            decision="FAIL",
            verification_passed=True,
            gate_decision="FAIL",
            checkpoint_sha256=manifest.checkpoint.sha256,
            gate_manifest_sha256=None,
            decided_at=now,
            software_version=__version__,
            summary=exc.message,
            reasons=[exc.message],
        )
        _write_gate_outputs(root, gate_report, decision)
        raise

    # Resolve gate dataset (strictly isolated from val and locked test)
    gate_manifest_sha256: str | None = None
    ordered_class_names: list[str]
    if dataset is not None:
        active_dataset: Dataset[tuple[torch.Tensor, int]] = dataset
        if class_names is not None:
            ordered_class_names = list(class_names)
        elif record.class_to_idx:
            ordered_class_names = [
                name for name, _ in sorted(record.class_to_idx.items(), key=lambda kv: kv[1])
            ]
        else:
            out_shape = manifest.model.io_spec.outputs[0].shape
            num_cls = out_shape[-1] if out_shape and out_shape[-1] > 1 else 2
            ordered_class_names = [f"class_{i}" for i in range(num_cls)]
    else:
        resolved_data_dir = (
            Path(data_dir)
            if data_dir is not None
            else Path(record.training_config.get("data_dir", load_config().data_dir))
        )
        resolved_gate_manifest = (
            Path(gate_manifest_path)
            if gate_manifest_path is not None
            else (resolved_data_dir / "pets" / "splits" / "gate.json")
        )
        if not resolved_gate_manifest.is_file():
            raise QualityGateError(
                f"Gate manifest not found: {resolved_gate_manifest}",
                details={"path": str(resolved_gate_manifest)},
            )
        raw_manifest = json.loads(resolved_gate_manifest.read_text(encoding="utf-8"))
        # Explicitly reject locked test or non-gate splits (no fallback to val/test)
        load_split_samples(resolved_gate_manifest, allow_locked_test=False)
        if raw_manifest.get("split") != "gate":
            raise QualityGateError(
                f"Gate evaluation requires split='gate', got {raw_manifest.get('split')!r}. "
                "Fallback to train, val, or test is forbidden.",
                details={
                    "path": str(resolved_gate_manifest),
                    "split": raw_manifest.get("split"),
                },
            )

        gate_manifest_sha256 = hash_file(resolved_gate_manifest)
        if not record.class_to_idx:
            raise QualityGateError(
                "Candidate is missing class_to_idx mapping required for classification evaluation."
            )
        ordered_class_names = [
            name for name, _ in sorted(record.class_to_idx.items(), key=lambda kv: kv[1])
        ]
        active_dataset = PetsManifestDataset(
            data_dir=resolved_data_dir,
            split="gate",
            manifest_path=resolved_gate_manifest,
            transform=build_eval_transforms(),
            class_to_idx=record.class_to_idx,
        )

    set_seed(int(record.training_config.get("seed", 42)))
    torch_device = resolve_device(device)
    active_model = (
        model
        if model is not None
        else _build_builtin_model(record, manifest, len(ordered_class_names))
    )

    ckpt_path = root / manifest.checkpoint.relative_path
    load_checkpoint_safetensors(
        active_model,
        ckpt_path,
        expected_sha256=manifest.checkpoint.sha256,
        device="cpu",
    )
    active_model = active_model.to(torch_device)

    loader = DataLoader(
        active_dataset,
        batch_size=batch_size,
        shuffle=False,
        num_workers=num_workers,
    )

    eval_error: str | None = None
    metrics: dict[str, Any] = {}
    try:
        metrics = evaluator.evaluate(
            model=active_model,
            loader=loader,
            device=torch_device,
            class_names=ordered_class_names,
        )
        metrics["model_size_mb"] = round(manifest.checkpoint.size_bytes / (1024 * 1024), 4)
        if measure_latency:
            metrics["latency_ms"] = round(
                _measure_inference_latency_ms(
                    model=active_model,
                    input_shape=manifest.model.io_spec.inputs[0].shape,
                    device=torch_device,
                ),
                4,
            )
    except ModelShipError as exc:
        eval_error = exc.message
        metrics = {"total_samples": 0}

    checks, gate_decision = evaluate_thresholds(
        metrics,
        active_gate_config,
        evaluation_error=eval_error,
    )

    sample_count = int(metrics.get("total_samples", 0))
    gate_report = GateReport(
        candidate_id=manifest.candidate_id,
        candidate_manifest_sha256=manifest_sha256,
        checkpoint_sha256=manifest.checkpoint.sha256,
        gate_manifest_sha256=gate_manifest_sha256,
        task=manifest.model.task,
        sample_count=sample_count,
        evaluated_at=datetime.now(tz=UTC).isoformat(),
        software_version=__version__,
        evaluation_config={
            "device": str(torch_device),
            "batch_size": batch_size,
            "num_workers": num_workers,
            "measure_latency": measure_latency,
        },
        metrics=metrics,
        thresholds=active_gate_config.to_thresholds_dict(),
        checks=checks,
        decision=gate_decision,
        error=eval_error,
    )

    reasons = [c.message for c in checks if c.status in ("FAIL", "INCOMPLETE")]
    if gate_decision == "INCOMPLETE" and not reasons:
        reasons = ["No quality thresholds were configured in QualityGateConfig."]

    final_decision: GateDecisionStatus = gate_decision
    summary = (
        f"Candidate '{manifest.candidate_id}' {final_decision} on {sample_count} gate samples."
    )
    decision_obj = QualityDecision(
        candidate_id=manifest.candidate_id,
        decision=final_decision,
        verification_passed=True,
        gate_decision=gate_decision,
        checkpoint_sha256=manifest.checkpoint.sha256,
        gate_manifest_sha256=gate_manifest_sha256,
        decided_at=gate_report.evaluated_at,
        software_version=__version__,
        summary=summary,
        reasons=reasons,
    )
    _write_gate_outputs(root, gate_report, decision_obj)
    return gate_report, decision_obj


def read_candidate_reports(candidate_dir: Path | str) -> dict[str, Any]:
    """Read durable verification, gate, and decision reports from a candidate directory."""
    root = Path(candidate_dir)
    if not root.is_dir():
        raise QualityGateError(
            f"Candidate directory not found: {root}",
            details={"candidate_dir": str(root)},
        )

    out: dict[str, Any] = {"candidate_dir": str(root)}
    ver_path = root / "verification_report.json"
    gate_path = root / "gate_report.json"
    dec_path = root / "quality_decision.json"
    cand_path = root / "candidate.json"

    if cand_path.is_file():
        out["candidate"] = CandidateRecord.model_validate_json(cand_path.read_text("utf-8"))
    if ver_path.is_file():
        out["verification_report"] = VerificationReport.model_validate_json(
            ver_path.read_text("utf-8")
        )
    if gate_path.is_file():
        out["gate_report"] = GateReport.model_validate_json(gate_path.read_text("utf-8"))
    if dec_path.is_file():
        out["quality_decision"] = QualityDecision.model_validate_json(dec_path.read_text("utf-8"))

    return out
