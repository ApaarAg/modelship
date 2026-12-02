"""Tests for MLflow 3 tracking integration and graceful fallback."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from modelship.train.config import TrainingConfig
from modelship.train.tracking import MLflowTracker


def test_mlflow_tracker_logs_params_metrics_and_artifact(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_mlflow = MagicMock()
    fake_mlflow.start_run.return_value = SimpleNamespace(info=SimpleNamespace(run_id="run-abc"))
    monkeypatch.setitem(sys.modules, "mlflow", fake_mlflow)

    ckpt = tmp_path / "best.safetensors"
    ckpt.write_bytes(b"weights")

    cfg = TrainingConfig(
        mlflow_tracking_uri=f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}",
        mlflow_experiment_name="test-exp",
        enable_mlflow=True,
    )
    tracker = MLflowTracker(cfg)
    tracker.start(split_manifest_digests={"train": "a" * 64, "val": "b" * 64})
    tracker.log_epoch({"train_loss": 0.5, "val_accuracy": 0.8}, step=1)
    status = tracker.finish(
        summary_metrics={"best_val_accuracy": 0.8},
        best_checkpoint_path=ckpt,
    )

    assert status["enabled"] is True
    assert status["available"] is True
    assert status["run_id"] == "run-abc"
    assert status["warning"] is None
    fake_mlflow.set_tracking_uri.assert_called_once()
    fake_mlflow.set_experiment.assert_called_once_with("test-exp")
    fake_mlflow.log_params.assert_called_once()
    fake_mlflow.log_metrics.assert_any_call({"train_loss": 0.5, "val_accuracy": 0.8}, step=1)
    fake_mlflow.log_artifact.assert_called_once_with(str(ckpt), artifact_path="checkpoints")
    fake_mlflow.end_run.assert_called_once()


def test_mlflow_tracker_warns_gracefully_when_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_mlflow = MagicMock()
    fake_mlflow.start_run.side_effect = RuntimeError("SQLite locked")
    monkeypatch.setitem(sys.modules, "mlflow", fake_mlflow)

    cfg = TrainingConfig(
        mlflow_tracking_uri=f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}",
        enable_mlflow=True,
    )
    tracker = MLflowTracker(cfg)
    tracker.start(split_manifest_digests={"train": "a" * 64})
    tracker.log_epoch({"train_loss": 0.5}, step=1)
    status = tracker.finish(
        summary_metrics={"best_val_accuracy": 0.5},
        best_checkpoint_path=tmp_path / "missing.safetensors",
    )

    assert status["enabled"] is True
    assert status["available"] is False
    assert "MLflow tracking unavailable" in str(status["warning"])
