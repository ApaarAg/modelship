"""Tests for ``mship data`` CLI commands and DVC pipeline configuration."""

from pathlib import Path

import yaml
from typer.testing import CliRunner

from modelship.cli.app import app
from tests.test_data_split_validate import _create_synthetic_pets_for_split

runner = CliRunner()


def test_data_cli_help() -> None:
    result = runner.invoke(app, ["data", "--help"])
    assert result.exit_code == 0
    for cmd in ("pull", "inspect", "split", "validate", "status"):
        assert cmd in result.stdout


def test_data_cli_inspect_split_validate_status_synthetic(tmp_path: Path) -> None:
    _create_synthetic_pets_for_split(
        tmp_path, num_classes=2, trainval_per_class=20, test_per_class=4
    )

    inspect_res = runner.invoke(app, ["data", "inspect", "--data-dir", str(tmp_path)])
    assert inspect_res.exit_code == 0
    assert "Inspected 48/48 valid images across 2 classes" in inspect_res.stdout

    split_res = runner.invoke(app, ["data", "split", "--data-dir", str(tmp_path), "--seed", "42"])
    assert split_res.exit_code == 0
    assert "train=26, val=6, gate=8, test=8" in split_res.stdout

    val_res = runner.invoke(
        app,
        ["data", "validate", "--data-dir", str(tmp_path), "--expected-classes", "2"],
    )
    assert val_res.exit_code == 0
    assert "Validation PASSED" in val_res.stdout

    status_res = runner.invoke(app, ["data", "status", "--data-dir", str(tmp_path)])
    assert status_res.exit_code == 0
    assert '"extracted_ready": true' in status_res.stdout


def test_dvc_pipeline_configuration_is_valid() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    dvc_yaml = repo_root / "dvc.yaml"
    params_yaml = repo_root / "params.yaml"

    assert dvc_yaml.is_file()
    assert params_yaml.is_file()
    assert (repo_root / ".dvc").is_dir()

    pipeline = yaml.safe_load(dvc_yaml.read_text(encoding="utf-8"))
    assert set(pipeline["stages"].keys()) == {"pull", "inspect", "split", "validate"}

    params = yaml.safe_load(params_yaml.read_text(encoding="utf-8"))
    assert params["data"]["seed"] == 42
    assert params["data"]["expected_classes"] == 37
