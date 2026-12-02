"""Tests for Stage 4 gate evaluation, data isolation, preprocessing checks, and custom models."""

import json
from pathlib import Path

import pytest
import torch

from modelship.candidate import create_candidate, create_candidate_from_run
from modelship.contracts import (
    ArtifactMetadata,
    DatasetMetadata,
    ModelMetadata,
    PreprocessSpec,
    PreprocessStep,
)
from modelship.data.split import split_pets_dataset
from modelship.exceptions import QualityGateError, TrainingError
from modelship.gates import QualityGateConfig, evaluate_candidate_gate, read_candidate_reports
from modelship.train import TrainingConfig, train_model, train_pets_model
from tests.test_data_split_validate import _create_synthetic_pets_for_split


def _prepare_pets_candidate(tmp_path: Path) -> tuple[Path, Path]:
    data_dir = tmp_path / "data"
    run_dir = tmp_path / "run_001"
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
        candidate_id="cand-gate-001",
        output_dir=tmp_path / "candidates",
    )
    return data_dir, cand_dir


def test_gate_evaluation_writes_reports_and_records_gate_digest(tmp_path: Path) -> None:
    data_dir, cand_dir = _prepare_pets_candidate(tmp_path)
    gate_cfg = QualityGateConfig(min_accuracy=0.0, max_model_size_mb=50.0)

    gate_report, decision = evaluate_candidate_gate(
        cand_dir,
        gate_config=gate_cfg,
        data_dir=data_dir,
        device="cpu",
        batch_size=4,
    )

    assert decision.decision == "PASS"
    assert decision.verification_passed is True
    assert gate_report.sample_count == 6
    assert gate_report.gate_manifest_sha256 is not None
    assert len(gate_report.gate_manifest_sha256) == 64
    assert (cand_dir / "verification_report.json").is_file()
    assert (cand_dir / "gate_report.json").is_file()
    assert (cand_dir / "quality_decision.json").is_file()

    reports = read_candidate_reports(cand_dir)
    assert reports["quality_decision"].decision == "PASS"


def test_gate_evaluation_rejects_locked_test_and_val_manifests(tmp_path: Path) -> None:
    data_dir, cand_dir = _prepare_pets_candidate(tmp_path)
    gate_cfg = QualityGateConfig(min_accuracy=0.0)

    # Locked test manifest must be rejected
    with pytest.raises(TrainingError, match="locked 'test' split"):
        evaluate_candidate_gate(
            cand_dir,
            gate_config=gate_cfg,
            gate_manifest_path=data_dir / "pets" / "splits" / "test.json",
            data_dir=data_dir,
            device="cpu",
        )

    # Validation manifest must be rejected (no fallback to val)
    with pytest.raises(QualityGateError, match="requires split='gate'"):
        evaluate_candidate_gate(
            cand_dir,
            gate_config=gate_cfg,
            gate_manifest_path=data_dir / "pets" / "splits" / "val.json",
            data_dir=data_dir,
            device="cpu",
        )


def test_gate_evaluation_blocks_tampered_candidate_and_preprocess_mismatch(tmp_path: Path) -> None:
    data_dir, cand_dir = _prepare_pets_candidate(tmp_path)

    # Preprocessing mismatch fails clearly
    wrong_pp = PreprocessSpec(
        pipeline_name="wrong-pipeline",
        steps=[PreprocessStep(name="resize", kind="resize", params={"shorter_side": 128})],
    )
    with pytest.raises(QualityGateError, match="Preprocessing specification mismatch"):
        evaluate_candidate_gate(
            cand_dir,
            gate_config=QualityGateConfig(min_accuracy=0.0),
            data_dir=data_dir,
            preprocess_spec=wrong_pp,
            device="cpu",
        )

    # Tampered artifact produces FAIL decision before loading weights
    (cand_dir / "artifacts" / "best.safetensors").write_bytes(b"tampered")
    gate_report, decision = evaluate_candidate_gate(
        cand_dir,
        gate_config=QualityGateConfig(min_accuracy=0.0),
        data_dir=data_dir,
        device="cpu",
    )
    assert decision.verification_passed is False
    assert decision.decision == "FAIL"
    assert gate_report.decision == "INCOMPLETE"


def test_gate_evaluation_supports_custom_arbitrary_pytorch_model(tmp_path: Path) -> None:
    class GrayscaleCustomNet(torch.nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.net = torch.nn.Sequential(
                torch.nn.Conv2d(1, 8, kernel_size=3, padding=1),
                torch.nn.ReLU(),
                torch.nn.AdaptiveAvgPool2d((1, 1)),
                torch.nn.Flatten(),
                torch.nn.Linear(8, 4),
            )

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            return self.net(x)

    train_ds = torch.utils.data.TensorDataset(
        torch.randn(12, 1, 32, 32),
        torch.tensor([i % 4 for i in range(12)], dtype=torch.long),
    )
    val_ds = torch.utils.data.TensorDataset(
        torch.randn(8, 1, 32, 32),
        torch.tensor([i % 4 for i in range(8)], dtype=torch.long),
    )
    gate_ds = torch.utils.data.TensorDataset(
        torch.randn(8, 1, 32, 32),
        torch.tensor([i % 4 for i in range(8)], dtype=torch.long),
    )

    run_dir = tmp_path / "custom_run"
    summary = train_model(
        TrainingConfig(
            run_dir=run_dir,
            model_name="grayscale-custom-net",
            num_classes=4,
            in_channels=1,
            input_height=32,
            input_width=32,
            epochs=1,
            batch_size=4,
            device="cpu",
            use_amp=False,
            enable_mlflow=False,
        ),
        model=GrayscaleCustomNet(),
        train_dataset=train_ds,
        val_dataset=val_ds,
        class_names=["c0", "c1", "c2", "c3"],
    )

    pp = PreprocessSpec(
        pipeline_name="grayscale-32x32",
        steps=[PreprocessStep(name="norm", kind="normalize", params={"channels": 1, "size": 32})],
    )
    dm = DatasetMetadata(
        name="custom-grayscale",
        dataset_version="1.0.0",
        format="tensor",
        num_rows=12,
        num_columns=2,
        artifact=ArtifactMetadata(
            relative_path="train.pt",
            sha256="b" * 64,
            size_bytes=128,
            media_type="application/octet-stream",
        ),
    )
    mm = ModelMetadata.from_json((run_dir / "model_metadata.json").read_bytes())

    cand_dir = create_candidate(
        checkpoint_path=summary["checkpoints"]["best"]["path"],
        model_metadata=mm,
        dataset_metadata=dm,
        preprocess_spec=pp,
        architecture="GrayscaleCustomNet",
        candidate_id="cand-custom-gray-001",
        output_dir=tmp_path / "candidates",
        class_to_idx={"c0": 0, "c1": 1, "c2": 2, "c3": 3},
        training_config=json.loads((run_dir / "training_config.json").read_text("utf-8")),
    )

    gate_report, decision = evaluate_candidate_gate(
        cand_dir,
        gate_config=QualityGateConfig(min_accuracy=0.0, max_latency_ms=5000.0),
        model=GrayscaleCustomNet(),
        dataset=gate_ds,
        class_names=["c0", "c1", "c2", "c3"],
        preprocess_spec=pp,
        device="cpu",
        measure_latency=True,
    )
    assert decision.decision == "PASS"
    assert gate_report.sample_count == 8
    assert "latency_ms" in gate_report.metrics
