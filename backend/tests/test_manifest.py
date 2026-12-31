"""Tests for candidate manifest serialization and checkpoint verification."""

from pathlib import Path

import pytest

from modelship.candidate import (
    load_manifest,
    save_manifest,
    validate_manifest_integrity,
)
from modelship.contracts import (
    ArtifactMetadata,
    CandidateManifest,
    DatasetMetadata,
    FeatureSpec,
    ModelIOSpec,
    ModelMetadata,
    PreprocessSpec,
    PreprocessStep,
)
from modelship.exceptions import ArtifactIntegrityError, ContractValidationError
from modelship.hashing import hash_file


def _build_valid_candidate(base_dir: Path) -> tuple[CandidateManifest, Path]:
    ckpt_dir = base_dir / "artifacts"
    ckpt_dir.mkdir(parents=True, exist_ok=True)
    ckpt_path = ckpt_dir / "model.bin"
    ckpt_bytes = b"trained-model-checkpoint-bytes"
    ckpt_path.write_bytes(ckpt_bytes)

    manifest = CandidateManifest(
        candidate_id="cand-pets-001",
        model=ModelMetadata(
            name="pets",
            model_version="0.1.0",
            framework="sklearn",
            task="classification",
            io_spec=ModelIOSpec(
                inputs=[FeatureSpec(name="features", dtype="float32", shape=[-1, 4])],
                outputs=[FeatureSpec(name="probs", dtype="float32", shape=[-1, 2])],
            ),
        ),
        dataset=DatasetMetadata(
            name="pets-data",
            dataset_version="1.0.0",
            format="csv",
            num_rows=100,
            num_columns=5,
            artifact=ArtifactMetadata(
                relative_path="data/pets.csv",
                sha256="b" * 64,
                size_bytes=512,
                media_type="text/csv",
            ),
        ),
        preprocess=PreprocessSpec(
            pipeline_name="basic",
            steps=[
                PreprocessStep(name="scale", kind="standard_scaler", params={"with_mean": True})
            ],
        ),
        checkpoint=ArtifactMetadata(
            relative_path="artifacts/model.bin",
            sha256=hash_file(ckpt_path),
            size_bytes=len(ckpt_bytes),
            media_type="application/octet-stream",
        ),
    )
    manifest_path = save_manifest(manifest, base_dir / "manifest.json")
    return manifest, manifest_path


def test_manifest_save_load_and_validate(tmp_path: Path) -> None:
    manifest, manifest_path = _build_valid_candidate(tmp_path)
    loaded = load_manifest(manifest_path)
    assert loaded == manifest

    verified = validate_manifest_integrity(manifest_path)
    assert verified == manifest


def test_manifest_detects_modified_checkpoint(tmp_path: Path) -> None:
    _, manifest_path = _build_valid_candidate(tmp_path)
    ckpt_path = tmp_path / "artifacts" / "model.bin"
    ckpt_path.write_bytes(b"tampered-checkpoint-bytes-0000")

    with pytest.raises(ArtifactIntegrityError, match="SHA-256 mismatch"):
        validate_manifest_integrity(manifest_path)


def test_manifest_detects_missing_checkpoint(tmp_path: Path) -> None:
    _, manifest_path = _build_valid_candidate(tmp_path)
    (tmp_path / "artifacts" / "model.bin").unlink()

    with pytest.raises(ArtifactIntegrityError, match="File not found"):
        validate_manifest_integrity(manifest_path)


def test_load_manifest_missing_or_invalid_json(tmp_path: Path) -> None:
    with pytest.raises(ArtifactIntegrityError, match="Manifest file not found"):
        load_manifest(tmp_path / "missing.json")

    bad_file = tmp_path / "bad.json"
    bad_file.write_text("{not-json", encoding="utf-8")
    with pytest.raises(ContractValidationError, match="Invalid CandidateManifest"):
        load_manifest(bad_file)
