"""Tests for ``mship train`` CLI commands."""

from pathlib import Path

from typer.testing import CliRunner

from modelship.cli.app import app
from modelship.data.split import split_pets_dataset
from tests.test_data_split_validate import _create_synthetic_pets_for_split

runner = CliRunner()


def test_train_cli_help() -> None:
    result = runner.invoke(app, ["train", "--help"])
    assert result.exit_code == 0
    for sub in ("run", "list", "show"):
        assert sub in result.stdout


def test_train_cli_run_list_show_synthetic(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    runs_dir = tmp_path / "runs"
    run_dir = runs_dir / "run_001"
    _create_synthetic_pets_for_split(
        data_dir, num_classes=3, trainval_per_class=10, test_per_class=2
    )
    split_pets_dataset(data_dir, seed=42)

    cfg_file = tmp_path / "train.yaml"
    cfg_file.write_text("epochs: 1\nbatch_size: 4\n", encoding="utf-8")

    run_res = runner.invoke(
        app,
        [
            "train",
            "run",
            "--config",
            str(cfg_file),
            "--data-dir",
            str(data_dir),
            "--run-dir",
            str(run_dir),
            "--lr",
            "0.001",
            "--weight-decay",
            "0.0001",
            "--seed",
            "42",
            "--device",
            "cpu",
            "--workers",
            "0",
            "--num-classes",
            "3",
            "--no-amp",
            "--no-pretrained",
            "--no-mlflow",
        ],
    )
    assert run_res.exit_code == 0, run_res.stdout + run_res.stderr
    assert "Training complete:" in run_res.stdout

    list_res = runner.invoke(app, ["train", "list", "--runs-dir", str(runs_dir)])
    assert list_res.exit_code == 0
    assert "run_001" in list_res.stdout

    show_res = runner.invoke(app, ["train", "show", str(run_dir)])
    assert show_res.exit_code == 0
    assert '"best_epoch": 1' in show_res.stdout


def test_train_list_handles_corrupt_summary(tmp_path: Path) -> None:
    runs_dir = tmp_path / "runs"
    bad_run = runs_dir / "broken_run"
    bad_run.mkdir(parents=True)
    (bad_run / "run_summary.json").write_text("{corrupt", encoding="utf-8")

    list_res = runner.invoke(app, ["train", "list", "--runs-dir", str(runs_dir)])
    assert list_res.exit_code == 0
    assert "corrupt run_summary.json" in list_res.stderr
