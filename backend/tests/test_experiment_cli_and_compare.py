"""Tests for ``mship experiment`` and ``mship model`` CLI commands and run comparison."""

import json
from pathlib import Path

from typer.testing import CliRunner

from modelship.cli.app import app
from modelship.data.split import split_pets_dataset
from tests.test_data_split_validate import _create_synthetic_pets_for_split

runner = CliRunner()


def test_experiment_and_model_cli_help() -> None:
    exp_help = runner.invoke(app, ["experiment", "--help"])
    assert exp_help.exit_code == 0
    for cmd in ("run", "list", "show", "compare"):
        assert cmd in exp_help.stdout

    model_help = runner.invoke(app, ["model", "--help"])
    assert model_help.exit_code == 0
    assert "summary" in model_help.stdout


def test_model_summary_cli_offline() -> None:
    res = runner.invoke(
        app,
        [
            "model",
            "summary",
            "--arch",
            "residual_cnn",
            "--base-channels",
            "16",
            "--blocks-per-stage",
            "1",
            "--json",
        ],
    )
    assert res.exit_code == 0
    payload = json.loads(res.stdout)
    assert payload["architecture"] == "residual_cnn"
    assert payload["output_shape"] == [1, 37]
    assert payload["total_params"] > 0


def test_experiment_run_list_show_compare_synthetic(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    runs_dir = tmp_path / "runs"
    _create_synthetic_pets_for_split(
        data_dir, num_classes=3, trainval_per_class=10, test_per_class=2
    )
    split_pets_dataset(data_dir, seed=42)

    run1 = runner.invoke(
        app,
        [
            "experiment",
            "run",
            "--arch",
            "custom_cnn",
            "--data-dir",
            str(data_dir),
            "--run-dir",
            str(runs_dir / "exp_custom"),
            "--epochs",
            "1",
            "--batch-size",
            "4",
            "--base-channels",
            "8",
            "--num-blocks",
            "2",
            "--norm",
            "none",
            "--optimizer",
            "adam",
            "--scheduler",
            "none",
            "--augmentation",
            "none",
            "--num-classes",
            "3",
            "--device",
            "cpu",
            "--no-amp",
            "--no-mlflow",
        ],
    )
    assert run1.exit_code == 0, run1.stdout + run1.stderr
    assert "arch=custom_cnn" in run1.stdout

    run2 = runner.invoke(
        app,
        [
            "experiment",
            "run",
            "--arch",
            "residual_cnn",
            "--data-dir",
            str(data_dir),
            "--run-dir",
            str(runs_dir / "exp_residual"),
            "--epochs",
            "1",
            "--batch-size",
            "4",
            "--base-channels",
            "8",
            "--blocks-per-stage",
            "1",
            "--optimizer",
            "sgd",
            "--scheduler",
            "step",
            "--num-classes",
            "3",
            "--device",
            "cpu",
            "--no-amp",
            "--no-mlflow",
        ],
    )
    assert run2.exit_code == 0, run2.stdout + run2.stderr
    assert "arch=residual_cnn" in run2.stdout

    list_res = runner.invoke(app, ["experiment", "list", "--runs-dir", str(runs_dir)])
    assert list_res.exit_code == 0
    assert "exp_custom" in list_res.stdout
    assert "exp_residual" in list_res.stdout

    show_res = runner.invoke(
        app,
        ["experiment", "show", "exp_custom", "--runs-dir", str(runs_dir)],
    )
    assert show_res.exit_code == 0
    summary = json.loads(show_res.stdout)
    assert summary["architecture"] == "custom_cnn"
    assert "eval_val" in summary

    cmp_res = runner.invoke(
        app,
        [
            "experiment",
            "compare",
            "exp_custom",
            "exp_residual",
            "--runs-dir",
            str(runs_dir),
            "--json",
        ],
    )
    assert cmp_res.exit_code == 0
    rows = json.loads(cmp_res.stdout)
    assert len(rows) == 2
    assert {r["architecture"] for r in rows} == {"custom_cnn", "residual_cnn"}
