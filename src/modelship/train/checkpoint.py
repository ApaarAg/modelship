"""Safetensors checkpointing and contract-compatible metadata persistence."""

import json
from pathlib import Path
from typing import Any

import torch
import torch.nn as nn
from safetensors.torch import load_file as load_safetensors_file
from safetensors.torch import save_file as save_safetensors_file

from modelship.contracts.canonical_json import canonical_dumps
from modelship.contracts.models import (
    ArtifactMetadata,
    FeatureSpec,
    ModelIOSpec,
    ModelMetadata,
)
from modelship.exceptions import TrainingError
from modelship.hashing import hash_file, verify_file_hash
from modelship.preprocess.transforms import build_preprocess_spec
from modelship.train.config import TrainingConfig


def save_checkpoint_safetensors(
    model: nn.Module,
    path: Path | str,
    *,
    metadata: dict[str, str] | None = None,
) -> tuple[Path, str]:
    """Save model state_dict as Safetensors and return ``(path, sha256)``."""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cpu_state = {
        key: tensor.detach().cpu().contiguous()
        for key, tensor in sorted(model.state_dict().items())
    }
    # safetensors serializes __metadata__ via an unsorted HashMap; pack multi-key
    # metadata under a single canonical key so file SHA-256 stays deterministic.
    normalized_meta: dict[str, str] | None = None
    if metadata:
        if len(metadata) == 1:
            normalized_meta = dict(metadata)
        else:
            normalized_meta = {"modelship": canonical_dumps(dict(metadata))}
    save_safetensors_file(cpu_state, str(out_path), metadata=normalized_meta)
    return out_path, hash_file(out_path)


def load_checkpoint_safetensors(
    model: nn.Module,
    path: Path | str,
    *,
    expected_sha256: str | None = None,
    device: torch.device | str = "cpu",
) -> nn.Module:
    """Load Safetensors weights into ``model``, optionally verifying SHA-256."""
    ckpt_path = Path(path)
    if not ckpt_path.is_file():
        raise TrainingError(
            f"Checkpoint file not found: {ckpt_path}",
            details={"path": str(ckpt_path)},
        )

    if expected_sha256 is not None:
        verify_file_hash(ckpt_path, expected_sha256)

    state_dict = load_safetensors_file(str(ckpt_path), device=str(device))
    model.load_state_dict(state_dict, strict=True)
    return model


def build_model_metadata(
    *,
    num_classes: int,
    model_version: str = "0.1.0",
) -> ModelMetadata:
    """Build a contract-compliant ``ModelMetadata`` record for ResNet18."""
    return ModelMetadata(
        name="oxford-pets-resnet18",
        model_version=model_version,
        framework="pytorch",
        task="image_classification",
        io_spec=ModelIOSpec(
            inputs=[FeatureSpec(name="image", dtype="float32", shape=[-1, 3, 224, 224])],
            outputs=[FeatureSpec(name="logits", dtype="float32", shape=[-1, num_classes])],
        ),
    )


def save_run_artifacts(
    *,
    run_dir: Path,
    config: TrainingConfig,
    class_to_idx: dict[str, int],
    history: list[dict[str, Any]],
    best_checkpoint_path: Path,
    best_checkpoint_sha256: str,
    final_checkpoint_path: Path,
    final_checkpoint_sha256: str,
    split_manifest_digests: dict[str, str],
    best_epoch: int,
    best_val_accuracy: float,
    best_val_loss: float,
    total_duration_seconds: float,
    device_used: str,
    mlflow_status: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Persist training config, class mapping, history, and contract-compatible metadata."""
    run_dir.mkdir(parents=True, exist_ok=True)
    resolved_run_dir = run_dir.resolve()

    config_path = run_dir / "training_config.json"
    config_path.write_text(config.model_dump_json(indent=2), encoding="utf-8")

    class_map_path = run_dir / "class_to_idx.json"
    class_map_path.write_text(
        json.dumps(class_to_idx, indent=2, sort_keys=True),
        encoding="utf-8",
    )

    history_path = run_dir / "history.json"
    history_path.write_text(json.dumps(history, indent=2), encoding="utf-8")

    model_metadata = build_model_metadata(num_classes=len(class_to_idx))
    preprocess_spec = build_preprocess_spec()

    best_rel = best_checkpoint_path.resolve().relative_to(resolved_run_dir).as_posix()
    final_rel = final_checkpoint_path.resolve().relative_to(resolved_run_dir).as_posix()

    best_artifact = ArtifactMetadata(
        relative_path=best_rel,
        sha256=best_checkpoint_sha256,
        size_bytes=best_checkpoint_path.stat().st_size,
        media_type="application/safetensors",
    )
    final_artifact = ArtifactMetadata(
        relative_path=final_rel,
        sha256=final_checkpoint_sha256,
        size_bytes=final_checkpoint_path.stat().st_size,
        media_type="application/safetensors",
    )

    model_metadata_path = run_dir / "model_metadata.json"
    model_metadata_path.write_text(model_metadata.to_canonical_json(), encoding="utf-8")

    preprocess_spec_path = run_dir / "preprocess_spec.json"
    preprocess_spec_path.write_text(preprocess_spec.to_canonical_json(), encoding="utf-8")

    best_artifact_path = run_dir / "best_checkpoint_artifact.json"
    best_artifact_path.write_text(best_artifact.to_canonical_json(), encoding="utf-8")

    summary: dict[str, Any] = {
        "run_id": run_dir.name,
        "run_dir": str(run_dir),
        "device_used": device_used,
        "best_epoch": best_epoch,
        "best_val_accuracy": best_val_accuracy,
        "best_val_loss": best_val_loss,
        "total_duration_seconds": total_duration_seconds,
        "num_classes": len(class_to_idx),
        "split_manifest_digests": split_manifest_digests,
        "checkpoints": {
            "best": {
                "path": str(best_checkpoint_path),
                "relative_path": best_rel,
                "sha256": best_checkpoint_sha256,
                "size_bytes": best_artifact.size_bytes,
            },
            "final": {
                "path": str(final_checkpoint_path),
                "relative_path": final_rel,
                "sha256": final_checkpoint_sha256,
                "size_bytes": final_artifact.size_bytes,
            },
        },
        "files": {
            "training_config": str(config_path),
            "class_to_idx": str(class_map_path),
            "history": str(history_path),
            "model_metadata": str(model_metadata_path),
            "preprocess_spec": str(preprocess_spec_path),
            "best_checkpoint_artifact": str(best_artifact_path),
        },
    }
    if mlflow_status is not None:
        summary["mlflow"] = mlflow_status

    summary_path = run_dir / "run_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    return summary
