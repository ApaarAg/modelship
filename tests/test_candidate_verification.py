"""Tests for Stage 2 independent candidate verification."""

import json
from pathlib import Path

from modelship.candidate import create_candidate_from_run, verify_candidate
from modelship.data.split import split_pets_dataset
from modelship.train.config import TrainingConfig
from modelship.train.trainer import train_pets_model
from tests.test_data_split_validate import _create_synthetic_pets_for_split


def _make_packaged_candidate(tmp_path: Path) -> Path:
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
    return create_candidate_from_run(
        run_dir,
        candidate_id="cand-verify-001",
        output_dir=tmp_path / "candidates",
    )


def test_verify_candidate_passes_on_valid_package(tmp_path: Path) -> None:
    cand_dir = _make_packaged_candidate(tmp_path)
    report = verify_candidate(cand_dir)

    assert report.passed is True
    assert report.candidate_id == "cand-verify-001"
    assert (cand_dir / "verification_report.json").is_file()
    assert all(c.status == "PASS" for c in report.checks)


def test_verify_candidate_detects_modified_and_missing_artifacts(tmp_path: Path) -> None:
    cand_dir = _make_packaged_candidate(tmp_path)
    ckpt = cand_dir / "artifacts" / "best.safetensors"
    ckpt.write_bytes(b"tampered-weights")

    tampered_report = verify_candidate(cand_dir)
    assert tampered_report.passed is False
    failed_ids = {c.check_id for c in tampered_report.checks if c.status == "FAIL"}
    assert "artifact:artifacts/best.safetensors" in failed_ids

    ckpt.unlink()
    missing_report = verify_candidate(cand_dir)
    assert missing_report.passed is False
    failed_ids_missing = {c.check_id for c in missing_report.checks if c.status == "FAIL"}
    assert "artifact:artifacts/best.safetensors" in failed_ids_missing


def test_verify_candidate_detects_unexpected_files_and_path_traversal(tmp_path: Path) -> None:
    cand_dir = _make_packaged_candidate(tmp_path)
    (cand_dir / "artifacts" / "sneaky.bin").write_bytes(b"rogue")

    report = verify_candidate(cand_dir)
    assert report.passed is False
    unexpected = [c for c in report.checks if c.check_id == "no_unexpected_files"][0]
    assert unexpected.status == "FAIL"
    assert "artifacts/sneaky.bin" in (unexpected.actual or "")

    # Path traversal in manifest.json
    manifest_path = cand_dir / "manifest.json"
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    raw["checkpoint"]["relative_path"] = "../escape.safetensors"
    manifest_path.write_text(json.dumps(raw), encoding="utf-8")

    traversal_report = verify_candidate(cand_dir)
    assert traversal_report.passed is False
    assert traversal_report.checks[1].check_id == "manifest_valid"
    assert traversal_report.checks[1].status == "FAIL"


def test_verify_candidate_detects_malformed_manifest_and_missing_dir(tmp_path: Path) -> None:
    missing_report = verify_candidate(tmp_path / "does_not_exist", write_report=False)
    assert missing_report.passed is False
    assert missing_report.checks[0].status == "FAIL"

    cand_dir = _make_packaged_candidate(tmp_path)
    (cand_dir / "manifest.json").write_text("{bad-json", encoding="utf-8")
    malformed_report = verify_candidate(cand_dir)
    assert malformed_report.passed is False
