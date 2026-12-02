"""Tests for Stage 5 candidate CLI commands and Python SDK."""

import json
from pathlib import Path

from typer.testing import CliRunner

import modelship
from modelship.cli.app import app
from modelship.data.split import split_pets_dataset
from modelship.gates import QualityGateConfig
from modelship.train import TrainingConfig, train_pets_model
from tests.test_data_split_validate import _create_synthetic_pets_for_split

runner = CliRunner()


def test_public_sdk_exports() -> None:
    for symbol in (
        "create_candidate",
        "create_candidate_from_run",
        "verify_candidate",
        "evaluate_candidate",
        "run_quality_gate",
        "read_candidate_reports",
    ):
        assert callable(getattr(modelship, symbol))


def test_candidate_cli_end_to_end_and_exit_codes(tmp_path: Path) -> None:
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

    help_res = runner.invoke(app, ["candidate", "--help"])
    assert help_res.exit_code == 0
    for cmd in ("create", "verify", "evaluate", "report", "validate"):
        assert cmd in help_res.stdout

    # 1. Create candidate
    create_res = runner.invoke(
        app,
        [
            "candidate",
            "create",
            "--run-dir",
            str(run_dir),
            "--candidate-id",
            "cand-cli-001",
            "--version",
            "1.0.0",
            "--output-dir",
            str(candidates_dir),
        ],
    )
    assert create_res.exit_code == 0, create_res.stdout + create_res.stderr
    cand_dir = candidates_dir / "cand-cli-001"
    assert cand_dir.is_dir()

    # 2. Verify candidate
    verify_res = runner.invoke(app, ["candidate", "verify", str(cand_dir)])
    assert verify_res.exit_code == 0
    assert "Verification PASSED" in verify_res.stdout

    # 3. Evaluate passing gate
    eval_pass = runner.invoke(
        app,
        [
            "candidate",
            "evaluate",
            str(cand_dir),
            "--data-dir",
            str(data_dir),
            "--min-accuracy",
            "0.0",
            "--device",
            "cpu",
        ],
    )
    assert eval_pass.exit_code == 0
    assert "Decision: PASS" in eval_pass.stdout

    # 4. Evaluate failing gate -> non-zero exit code
    eval_fail = runner.invoke(
        app,
        [
            "candidate",
            "evaluate",
            str(cand_dir),
            "--data-dir",
            str(data_dir),
            "--min-accuracy",
            "0.9999",
            "--device",
            "cpu",
        ],
    )
    assert eval_fail.exit_code == 1
    assert "Decision: FAIL" in eval_fail.stdout

    # 5. Report command
    report_res = runner.invoke(app, ["candidate", "report", str(cand_dir), "--json"])
    assert report_res.exit_code == 0
    payload = json.loads(report_res.stdout)
    assert payload["quality_decision"]["decision"] == "FAIL"

    # 6. SDK run_quality_gate convenience function
    sdk_decision = modelship.run_quality_gate(
        cand_dir,
        gate_config=QualityGateConfig(min_accuracy=0.0),
        data_dir=data_dir,
        device="cpu",
    )
    assert sdk_decision.decision == "PASS"

    # 7. Tampered artifact -> verify exits 1
    (cand_dir / "artifacts" / "best.safetensors").write_bytes(b"corrupt")
    verify_bad = runner.invoke(app, ["candidate", "verify", str(cand_dir)])
    assert verify_bad.exit_code == 1
    assert "Verification FAILED" in verify_bad.stdout
