"""Tests for Stage 1 candidate contracts and packaging."""

import json
from pathlib import Path

import pytest
import torch

from modelship.candidate.manifest import validate_manifest_integrity
from modelship.candidate.models import CandidateRecord
from modelship.candidate.packager import create_candidate, create_candidate_from_run
from modelship.contracts import (
    ArtifactMetadata,
    DatasetMetadata,
    FeatureSpec,
    ModelIOSpec,
    ModelMetadata,
    PreprocessSpec,
    PreprocessStep,
)
from modelship.data.split import split_pets_dataset
from modelship.exceptions import CandidateError
from modelship.train.config import TrainingConfig
from modelship.train.trainer import train_pets_model
from tests.test_data_split_validate import _create_synthetic_pets_for_split


def test_create_candidate_from_run_packages_and_prevents_overwrite(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    run_dir = tmp_path / "run_001"
    candidates_dir = tmp_path / "candidates"
    _create_synthetic_pets_for_split(
        data_dir, num_classes=3, trainval_per_class=10, test_per_class=2
    )
    split_pets_dataset(data_dir, seed=42)

    train_pets_model(
        TrainingConfig(
            data_dir=data_dir,
            run_dir=run_dir,
            architecture="custom_cnn",
            base_channels=8,
            num_blocks=2,
            norm="none",
            epochs=1,
            batch_size=4,
            device="cpu",
            use_amp=False,
            num_classes=3,
            enable_mlflow=False,
        )
    )

    cand_dir = create_candidate_from_run(
        run_dir,
        candidate_id="cand-pets-custom-001",
        model_version="1.2.0",
        output_dir=candidates_dir,
    )
    assert (cand_dir / "manifest.json").is_file()
    assert (cand_dir / "candidate.json").is_file()
    assert (cand_dir / "artifacts" / "best.safetensors").is_file()
    assert (cand_dir / "artifacts" / "model_metadata.json").is_file()
    assert (cand_dir / "artifacts" / "preprocess_spec.json").is_file()

    manifest = validate_manifest_integrity(cand_dir / "manifest.json")
    assert manifest.candidate_id == "cand-pets-custom-001"
    assert manifest.model.model_version == "1.2.0"

    record = CandidateRecord.model_validate_json((cand_dir / "candidate.json").read_text())
    assert record.architecture == "custom_cnn"
    assert record.checkpoint_sha256 == manifest.checkpoint.sha256

    # Never overwrite an existing candidate
    with pytest.raises(CandidateError, match="already exists"):
        create_candidate_from_run(
            run_dir,
            candidate_id="cand-pets-custom-001",
            output_dir=candidates_dir,
        )


def test_create_candidate_explicit_for_arbitrary_model_and_missing_ckpt(tmp_path: Path) -> None:
    ckpt = tmp_path / "custom_weights.safetensors"
    from safetensors.torch import save_file

    save_file({"linear.weight": torch.zeros(4, 16)}, str(ckpt))

    dummy_ds = tmp_path / "dataset.bin"
    dummy_ds.write_bytes(b"dataset-index")

    mm = ModelMetadata(
        name="custom-tabular-mlp",
        model_version="0.2.0",
        framework="pytorch",
        task="classification",
        io_spec=ModelIOSpec(
            inputs=[FeatureSpec(name="features", dtype="float32", shape=[-1, 16])],
            outputs=[FeatureSpec(name="logits", dtype="float32", shape=[-1, 4])],
        ),
    )
    dm = DatasetMetadata(
        name="custom-tabular",
        dataset_version="1.0.0",
        format="parquet",
        num_rows=100,
        num_columns=16,
        artifact=ArtifactMetadata(
            relative_path="dataset.bin",
            sha256="a" * 64,
            size_bytes=dummy_ds.stat().st_size,
            media_type="application/octet-stream",
        ),
    )
    pp = PreprocessSpec(
        pipeline_name="tabular-standardize",
        steps=[PreprocessStep(name="scale", kind="zscore", params={"clip": False})],
    )

    cand_dir = create_candidate(
        checkpoint_path=ckpt,
        model_metadata=mm,
        dataset_metadata=dm,
        preprocess_spec=pp,
        architecture="TabularMLP",
        output_dir=tmp_path / "cands",
    )
    assert cand_dir.is_dir()
    record = CandidateRecord.model_validate_json((cand_dir / "candidate.json").read_text())
    assert record.architecture == "TabularMLP"
    assert record.candidate_id.startswith("custom-tabular-mlp-v0.2.0-")

    with pytest.raises(CandidateError, match="Checkpoint file not found"):
        create_candidate(
            checkpoint_path=tmp_path / "missing.safetensors",
            model_metadata=mm,
            dataset_metadata=dm,
            preprocess_spec=pp,
            architecture="TabularMLP",
            output_dir=tmp_path / "cands",
        )


def test_create_candidate_from_run_rejects_missing_metadata(tmp_path: Path) -> None:
    bad_run = tmp_path / "bad_run"
    bad_run.mkdir()
    (bad_run / "run_summary.json").write_text(json.dumps({"checkpoints": {}}), encoding="utf-8")

    with pytest.raises(CandidateError, match="Checkpoint 'best' metadata missing"):
        create_candidate_from_run(bad_run)
