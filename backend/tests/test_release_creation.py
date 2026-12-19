"""Tests for Stage 1 release creation, immutable receipts, and collision checks."""

import json
from pathlib import Path

import pytest
import torch

from modelship.candidate import create_candidate
from modelship.contracts import (
    ArtifactMetadata,
    DatasetMetadata,
    FeatureSpec,
    ModelIOSpec,
    ModelMetadata,
    PreprocessSpec,
    PreprocessStep,
)
from modelship.exceptions import ReleaseError
from modelship.gates import QualityGateConfig, evaluate_candidate_gate
from modelship.receipts.lifecycle import (
    compute_receipt_sha256,
    create_release,
    list_releases,
    load_release,
    load_release_receipt,
)


def _make_evaluated_candidate(
    tmp_path: Path,
    *,
    candidate_id: str = "cand-rel-001",
    min_accuracy: float | None = 0.0,
    tamper_after_eval: bool = False,
) -> Path:
    from safetensors.torch import save_file

    class TinyNet(torch.nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.linear = torch.nn.Linear(8, 3)

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            return self.linear(x)

    ckpt = tmp_path / f"{candidate_id}_weights.safetensors"
    model = TinyNet()
    save_file(
        {k: v.detach().cpu() for k, v in sorted(model.state_dict().items())},
        str(ckpt),
    )

    mm = ModelMetadata(
        name="tiny-tabular",
        model_version="1.0.0",
        framework="pytorch",
        task="classification",
        io_spec=ModelIOSpec(
            inputs=[FeatureSpec(name="x", dtype="float32", shape=[-1, 8])],
            outputs=[FeatureSpec(name="logits", dtype="float32", shape=[-1, 3])],
        ),
    )
    dm = DatasetMetadata(
        name="tiny-data",
        dataset_version="1.0.0",
        format="tensor",
        num_rows=10,
        num_columns=8,
        artifact=ArtifactMetadata(
            relative_path="train.pt",
            sha256="a" * 64,
            size_bytes=64,
            media_type="application/octet-stream",
        ),
    )
    pp = PreprocessSpec(
        pipeline_name="identity",
        steps=[PreprocessStep(name="scale", kind="zscore", params={"scale": True})],
    )

    cand_dir = create_candidate(
        checkpoint_path=ckpt,
        model_metadata=mm,
        dataset_metadata=dm,
        preprocess_spec=pp,
        architecture="TinyNet",
        candidate_id=candidate_id,
        output_dir=tmp_path / "candidates",
        class_to_idx={"c0": 0, "c1": 1, "c2": 2},
    )

    gate_ds = torch.utils.data.TensorDataset(
        torch.randn(6, 8),
        torch.tensor([0, 1, 2, 0, 1, 2], dtype=torch.long),
    )
    gate_cfg = (
        QualityGateConfig(min_accuracy=min_accuracy)
        if min_accuracy is not None
        else QualityGateConfig()
    )
    evaluate_candidate_gate(
        cand_dir,
        gate_config=gate_cfg,
        model=TinyNet(),
        dataset=gate_ds,
        class_names=["c0", "c1", "c2"],
        preprocess_spec=pp,
        device="cpu",
    )

    if tamper_after_eval:
        (cand_dir / "artifacts" / f"{candidate_id}_weights.safetensors").write_bytes(b"corrupted")

    return cand_dir


def test_create_release_and_deterministic_receipt(tmp_path: Path) -> None:
    cand_dir = _make_evaluated_candidate(tmp_path)
    releases_dir = tmp_path / "releases"

    rec = create_release(
        cand_dir,
        release_version="1.0.0",
        output_dir=releases_dir,
        created_at="2026-12-02T12:00:00+00:00",
    )
    assert rec.status == "CREATED"  # Never automatically ACTIVE
    assert rec.release_version == "1.0.0"
    assert rec.gate_decision == "PASS"

    rel_dir = releases_dir / rec.release_id
    assert (rel_dir / "release.json").is_file()
    assert (rel_dir / "receipt.json").is_file()
    assert (rel_dir / "receipt.sha256").is_file()
    # Large weights are referenced, not copied into release_dir
    assert not (rel_dir / "cand-rel-001_weights.safetensors").exists()

    receipt = load_release_receipt(rec.release_id, output_dir=releases_dir)
    assert compute_receipt_sha256(receipt) == rec.receipt_sha256
    assert receipt.gate_sample_count == 6
    assert "accuracy_bps" in receipt.metrics_scaled

    # Determinism: identical timestamp + inputs yield identical receipt SHA-256
    rec2 = create_release(
        cand_dir,
        release_version="1.0.0",
        release_id=rec.release_id,
        output_dir=tmp_path / "releases_copy",
        created_at="2026-12-02T12:00:00+00:00",
    )
    assert rec2.receipt_sha256 == rec.receipt_sha256

    assert load_release(rec.release_id, output_dir=releases_dir) == rec
    assert len(list_releases(output_dir=releases_dir)) == 1


def test_failed_incomplete_and_tampered_candidates_cannot_be_released(tmp_path: Path) -> None:
    releases_dir = tmp_path / "releases"

    failed_cand = _make_evaluated_candidate(tmp_path, candidate_id="cand-fail", min_accuracy=1.0)
    with pytest.raises(ReleaseError, match="not eligible for release"):
        create_release(failed_cand, release_version="1.0.0", output_dir=releases_dir)

    incomplete_cand = _make_evaluated_candidate(
        tmp_path, candidate_id="cand-incomplete", min_accuracy=None
    )
    with pytest.raises(ReleaseError, match="not eligible for release"):
        create_release(incomplete_cand, release_version="1.0.0", output_dir=releases_dir)

    tampered_cand = _make_evaluated_candidate(
        tmp_path, candidate_id="cand-tamper", min_accuracy=0.0, tamper_after_eval=True
    )
    with pytest.raises(ReleaseError, match="Candidate verification failed"):
        create_release(tampered_cand, release_version="1.0.0", output_dir=releases_dir)

    # Missing gate evidence
    cand_no_gate = _make_evaluated_candidate(tmp_path, candidate_id="cand-nogate", min_accuracy=0.0)
    (cand_no_gate / "gate_report.json").unlink()
    with pytest.raises(ReleaseError, match="Required candidate evidence missing"):
        create_release(cand_no_gate, release_version="1.0.0", output_dir=releases_dir)


def test_release_id_and_version_collisions_are_rejected(tmp_path: Path) -> None:
    cand_dir = _make_evaluated_candidate(tmp_path)
    releases_dir = tmp_path / "releases"
    rec = create_release(cand_dir, release_version="1.0.0", output_dir=releases_dir)

    # Duplicate release_id rejected
    with pytest.raises(ReleaseError, match="already exists"):
        create_release(
            cand_dir,
            release_version="1.0.1",
            release_id=rec.release_id,
            output_dir=releases_dir,
        )

    # Duplicate version for same model rejected
    with pytest.raises(ReleaseError, match="Release version '1.0.0' already exists"):
        create_release(
            cand_dir,
            release_version="1.0.0",
            release_id="rel-custom-other-id",
            output_dir=releases_dir,
        )

    # Ensure original release record was never overwritten
    raw = json.loads((releases_dir / rec.release_id / "release.json").read_text("utf-8"))
    assert raw["release_id"] == rec.release_id
