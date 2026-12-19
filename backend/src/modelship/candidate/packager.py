"""General-purpose candidate packaging from training runs or explicit artifacts."""

import json
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import torch

from modelship.candidate.manifest import save_manifest, validate_manifest_integrity
from modelship.candidate.models import CandidateRecord
from modelship.config import load_config
from modelship.contracts import (
    ArtifactMetadata,
    CandidateManifest,
    DatasetMetadata,
    ModelMetadata,
    PreprocessSpec,
)
from modelship.exceptions import CandidateError, ModelShipError
from modelship.hashing import hash_file
from modelship.version import __version__

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _validate_candidate_id(candidate_id: str) -> str:
    cleaned = candidate_id.strip()
    if not cleaned or not _SAFE_ID_RE.match(cleaned) or cleaned in (".", ".."):
        raise CandidateError(
            f"Invalid candidate_id {candidate_id!r}; use only letters, digits, '.', '_', '-'.",
            details={"candidate_id": candidate_id},
        )
    return cleaned


def _copy_artifact_to_dir(
    source_path: Path,
    dest_path: Path,
    *,
    media_type: str,
    candidate_root: Path,
) -> ArtifactMetadata:
    if not source_path.is_file():
        raise CandidateError(
            f"Required artifact file not found: {source_path}",
            details={"path": str(source_path)},
        )
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source_path, dest_path)
    rel_posix = dest_path.resolve().relative_to(candidate_root.resolve()).as_posix()
    return ArtifactMetadata(
        relative_path=rel_posix,
        sha256=hash_file(dest_path),
        size_bytes=dest_path.stat().st_size,
        media_type=media_type,
    )


def _write_json_artifact(
    payload: str,
    dest_path: Path,
    *,
    media_type: str,
    candidate_root: Path,
) -> ArtifactMetadata:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    dest_path.write_text(payload, encoding="utf-8")
    rel_posix = dest_path.resolve().relative_to(candidate_root.resolve()).as_posix()
    return ArtifactMetadata(
        relative_path=rel_posix,
        sha256=hash_file(dest_path),
        size_bytes=dest_path.stat().st_size,
        media_type=media_type,
    )


def create_candidate(
    *,
    checkpoint_path: Path | str,
    model_metadata: ModelMetadata,
    dataset_metadata: DatasetMetadata,
    preprocess_spec: PreprocessSpec,
    architecture: str,
    candidate_id: str | None = None,
    output_dir: Path | str | None = None,
    framework_version: str | None = None,
    checkpoint_format: str | None = None,
    run_id: str | None = None,
    dataset_manifest_digests: dict[str, str] | None = None,
    training_config: dict[str, Any] | None = None,
    class_to_idx: dict[str, int] | None = None,
    eval_references: dict[str, Any] | None = None,
) -> Path:
    """Package trained model weights and contracts into a verified candidate directory.

    Never overwrites an existing candidate directory and never copies dataset files.
    """
    src_ckpt = Path(checkpoint_path)
    if not src_ckpt.is_file():
        raise CandidateError(
            f"Checkpoint file not found: {src_ckpt}",
            details={"path": str(src_ckpt)},
        )

    ckpt_sha256 = hash_file(src_ckpt)
    resolved_id = _validate_candidate_id(
        candidate_id or f"{model_metadata.name}-v{model_metadata.model_version}-{ckpt_sha256[:12]}"
    )

    candidates_root = (
        Path(output_dir) if output_dir is not None else (load_config().artifacts_dir / "candidates")
    )
    candidate_dir = candidates_root / resolved_id
    if candidate_dir.exists():
        raise CandidateError(
            f"Candidate '{resolved_id}' already exists at {candidate_dir}. "
            "Refusing to overwrite an existing candidate.",
            details={"candidate_id": resolved_id, "path": str(candidate_dir)},
        )

    artifacts_dir = candidate_dir / "artifacts"
    inferred_format = checkpoint_format or src_ckpt.suffix.lstrip(".").lower() or "safetensors"
    media_type = (
        "application/safetensors"
        if inferred_format == "safetensors"
        else "application/octet-stream"
    )

    try:
        artifacts_dir.mkdir(parents=True, exist_ok=False)
        checkpoint_artifact = _copy_artifact_to_dir(
            src_ckpt,
            artifacts_dir / src_ckpt.name,
            media_type=media_type,
            candidate_root=candidate_dir,
        )

        extra_artifacts: list[ArtifactMetadata] = [
            _write_json_artifact(
                model_metadata.to_canonical_json(),
                artifacts_dir / "model_metadata.json",
                media_type="application/json",
                candidate_root=candidate_dir,
            ),
            _write_json_artifact(
                preprocess_spec.to_canonical_json(),
                artifacts_dir / "preprocess_spec.json",
                media_type="application/json",
                candidate_root=candidate_dir,
            ),
        ]

        if class_to_idx:
            extra_artifacts.append(
                _write_json_artifact(
                    json.dumps(class_to_idx, indent=2, sort_keys=True),
                    artifacts_dir / "class_to_idx.json",
                    media_type="application/json",
                    candidate_root=candidate_dir,
                )
            )

        if training_config:
            extra_artifacts.append(
                _write_json_artifact(
                    json.dumps(training_config, indent=2, sort_keys=True),
                    artifacts_dir / "training_config.json",
                    media_type="application/json",
                    candidate_root=candidate_dir,
                )
            )

        manifest = CandidateManifest(
            candidate_id=resolved_id,
            model=model_metadata,
            dataset=dataset_metadata,
            preprocess=preprocess_spec,
            checkpoint=checkpoint_artifact,
            extra_artifacts=extra_artifacts,
        )
        manifest_path = save_manifest(manifest, candidate_dir / "manifest.json")
        manifest_sha256 = hash_file(manifest_path)

        record = CandidateRecord(
            candidate_id=resolved_id,
            created_at=datetime.now(tz=UTC).isoformat(),
            software_version=__version__,
            model_version=model_metadata.model_version,
            architecture=architecture,
            framework=model_metadata.framework,
            framework_version=framework_version or torch.__version__,
            run_id=run_id,
            checkpoint_format=inferred_format,
            checkpoint_sha256=checkpoint_artifact.sha256,
            checkpoint_size_bytes=checkpoint_artifact.size_bytes,
            dataset_manifest_digests=dict(dataset_manifest_digests or {}),
            training_config=dict(training_config or {}),
            class_to_idx=dict(class_to_idx or {}),
            eval_references=dict(eval_references or {}),
            manifest_path="manifest.json",
            manifest_sha256=manifest_sha256,
        )
        (candidate_dir / "candidate.json").write_text(
            json.dumps(record.model_dump(mode="python"), indent=2, sort_keys=True),
            encoding="utf-8",
        )

        # Verify all packaged artifacts immediately after writing
        validate_manifest_integrity(manifest_path, base_dir=candidate_dir)
    except Exception as exc:
        if candidate_dir.exists():
            shutil.rmtree(candidate_dir, ignore_errors=True)
        if isinstance(exc, ModelShipError):
            raise
        raise CandidateError(
            f"Failed to package candidate '{resolved_id}': {exc}",
            details={"candidate_id": resolved_id},
        ) from exc

    return candidate_dir


def _build_dataset_metadata_from_run(
    *,
    data_dir: Path,
    training_config: dict[str, Any],
    manifest_digests: dict[str, str],
) -> DatasetMetadata:
    """Resolve ``DatasetMetadata`` from the run's split manifest without fabricating values."""
    split_path = data_dir / "pets" / "splits" / "train.json"
    if not split_path.is_file():
        raise CandidateError(
            "Dataset metadata could not be resolved because train split manifest is missing: "
            f"{split_path}. Pass explicit dataset_metadata if packaging a non-Pets model.",
            details={"split_path": str(split_path)},
        )

    split_data = json.loads(split_path.read_text(encoding="utf-8"))
    split_sha = hash_file(split_path)
    expected_sha = manifest_digests.get("train")
    if expected_sha and expected_sha != split_sha:
        raise CandidateError(
            "Train split manifest SHA-256 on disk does not match training run digest.",
            details={"expected": expected_sha, "actual": split_sha},
        )

    samples = split_data.get("samples", [])
    return DatasetMetadata(
        name=str(split_data.get("dataset", "unknown")),
        dataset_version=f"seed-{split_data.get('seed', training_config.get('seed', 'unknown'))}",
        format="json-manifest",
        num_rows=int(split_data.get("count", len(samples))),
        num_columns=len(samples[0]) if samples else 1,
        artifact=ArtifactMetadata(
            relative_path="train.json",
            sha256=split_sha,
            size_bytes=split_path.stat().st_size,
            media_type="application/json",
        ),
    )


def create_candidate_from_run(
    run_dir: Path | str,
    *,
    candidate_id: str | None = None,
    model_version: str | None = None,
    output_dir: Path | str | None = None,
    preprocess_spec: PreprocessSpec | None = None,
    model_metadata: ModelMetadata | None = None,
    dataset_metadata: DatasetMetadata | None = None,
    checkpoint_which: str = "best",
) -> Path:
    """Package a ModelShip training run directory into a release candidate."""
    run_root = Path(run_dir)
    summary_path = run_root / "run_summary.json"
    if not summary_path.is_file():
        raise CandidateError(
            f"run_summary.json not found in {run_root}",
            details={"run_dir": str(run_root)},
        )

    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    files_map = summary.get("files", {})

    ckpt_info = summary.get("checkpoints", {}).get(checkpoint_which)
    if not ckpt_info:
        raise CandidateError(
            f"Checkpoint '{checkpoint_which}' metadata missing in {summary_path}",
            details={"run_dir": str(run_root), "checkpoint": checkpoint_which},
        )

    ckpt_path = Path(ckpt_info["path"])
    if not ckpt_path.is_file() and "relative_path" in ckpt_info:
        ckpt_path = run_root / ckpt_info["relative_path"]
    if not ckpt_path.is_file():
        raise CandidateError(
            f"Checkpoint file missing on disk: {ckpt_path}",
            details={"path": str(ckpt_path)},
        )

    actual_ckpt_sha = hash_file(ckpt_path)
    expected_ckpt_sha = ckpt_info.get("sha256")
    if expected_ckpt_sha and actual_ckpt_sha != expected_ckpt_sha:
        raise CandidateError(
            "Run checkpoint SHA-256 mismatch before packaging.",
            details={"expected": expected_ckpt_sha, "actual": actual_ckpt_sha},
        )

    if model_metadata is None:
        mm_path = Path(files_map.get("model_metadata", run_root / "model_metadata.json"))
        if not mm_path.is_file():
            raise CandidateError(
                f"model_metadata.json not found in {run_root}",
                details={"path": str(mm_path)},
            )
        loaded_mm = ModelMetadata.from_json(mm_path.read_bytes())
        if model_version is not None:
            model_metadata = ModelMetadata(
                name=loaded_mm.name,
                model_version=model_version,
                framework=loaded_mm.framework,
                task=loaded_mm.task,
                io_spec=loaded_mm.io_spec,
            )
        else:
            model_metadata = loaded_mm
    elif model_version is not None:
        model_metadata = ModelMetadata(
            name=model_metadata.name,
            model_version=model_version,
            framework=model_metadata.framework,
            task=model_metadata.task,
            io_spec=model_metadata.io_spec,
        )

    if preprocess_spec is None:
        pp_path = Path(files_map.get("preprocess_spec", run_root / "preprocess_spec.json"))
        if not pp_path.is_file():
            raise CandidateError(
                f"preprocess_spec.json not found in {run_root}; supply --preprocess-spec.",
                details={"path": str(pp_path)},
            )
        preprocess_spec = PreprocessSpec.from_json(pp_path.read_bytes())

    tc_path = Path(files_map.get("training_config", run_root / "training_config.json"))
    training_config: dict[str, Any] = (
        json.loads(tc_path.read_text(encoding="utf-8")) if tc_path.is_file() else {}
    )

    c2i_path = Path(files_map.get("class_to_idx", run_root / "class_to_idx.json"))
    class_to_idx: dict[str, int] = (
        json.loads(c2i_path.read_text(encoding="utf-8")) if c2i_path.is_file() else {}
    )

    manifest_digests = dict(summary.get("split_manifest_digests", {}))
    if dataset_metadata is None:
        data_dir = Path(training_config.get("data_dir", load_config().data_dir))
        dataset_metadata = _build_dataset_metadata_from_run(
            data_dir=data_dir,
            training_config=training_config,
            manifest_digests=manifest_digests,
        )

    eval_refs: dict[str, Any] = {
        "best_epoch": summary.get("best_epoch"),
        "best_val_accuracy": summary.get("best_val_accuracy"),
        "best_val_loss": summary.get("best_val_loss"),
    }
    if "eval_val" in summary:
        eval_refs["eval_val"] = summary["eval_val"]

    resolved_arch = summary.get("architecture") or training_config.get("architecture")
    if not resolved_arch:
        if model_metadata.name == "oxford-pets-resnet18":
            resolved_arch = "resnet18"
        else:
            raise CandidateError(
                "Architecture identifier missing in run_summary.json and training_config.json; "
                "use create_candidate(..., architecture=...) to specify it explicitly.",
                details={"run_dir": str(run_root)},
            )

    return create_candidate(
        checkpoint_path=ckpt_path,
        model_metadata=model_metadata,
        dataset_metadata=dataset_metadata,
        preprocess_spec=preprocess_spec,
        architecture=str(resolved_arch),
        candidate_id=candidate_id,
        output_dir=output_dir,
        run_id=str(summary.get("run_id", run_root.name)),
        dataset_manifest_digests=manifest_digests,
        training_config=training_config,
        class_to_idx=class_to_idx,
        eval_references=eval_refs,
    )
