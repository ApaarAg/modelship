"""Tests for ResNet18 model, reproducibility, checkpointing, and synthetic training loop."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import torch
from pydantic import ValidationError

from modelship.candidate import verify_artifact
from modelship.contracts import ArtifactMetadata, ModelMetadata, PreprocessSpec
from modelship.data.split import split_pets_dataset
from modelship.exceptions import ArtifactIntegrityError, TrainingError
from modelship.train.checkpoint import load_checkpoint_safetensors, save_checkpoint_safetensors
from modelship.train.config import TrainingConfig
from modelship.train.model import build_resnet18_classifier, resolve_device
from modelship.train.reproducibility import set_seed
from modelship.train.trainer import train_model, train_pets_model
from tests.test_data_split_validate import _create_synthetic_pets_for_split


def test_resnet18_output_shape_and_device() -> None:
    model = build_resnet18_classifier(num_classes=37, pretrained=False)
    x = torch.randn(2, 3, 224, 224)
    logits = model(x)
    assert logits.shape == (2, 37)

    assert resolve_device("cpu") == torch.device("cpu")
    with pytest.raises(TrainingError, match="num_classes must be >= 2"):
        build_resnet18_classifier(num_classes=1, pretrained=False)


def test_set_seed_is_reproducible() -> None:
    set_seed(123)
    a = torch.randn(4, 4)
    set_seed(123)
    b = torch.randn(4, 4)
    assert torch.equal(a, b)


def test_checkpoint_save_load_and_sha256_verification(tmp_path: Path) -> None:
    model_a = build_resnet18_classifier(num_classes=3, pretrained=False)
    ckpt_path, sha256 = save_checkpoint_safetensors(
        model_a,
        tmp_path / "weights.safetensors",
        metadata={"epoch": "1"},
    )
    assert ckpt_path.is_file()
    assert len(sha256) == 64

    model_b = build_resnet18_classifier(num_classes=3, pretrained=False)
    load_checkpoint_safetensors(model_b, ckpt_path, expected_sha256=sha256)

    for p_a, p_b in zip(model_a.parameters(), model_b.parameters(), strict=True):
        assert torch.equal(p_a, p_b)

    with pytest.raises(ArtifactIntegrityError, match="SHA-256 mismatch"):
        load_checkpoint_safetensors(model_b, ckpt_path, expected_sha256="0" * 64)


def test_training_loop_synthetic_dataset_and_artifacts(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    run_dir = tmp_path / "run_001"
    _create_synthetic_pets_for_split(
        data_dir, num_classes=3, trainval_per_class=10, test_per_class=2
    )
    split_pets_dataset(data_dir, seed=42)

    cfg = TrainingConfig(
        data_dir=data_dir,
        run_dir=run_dir,
        epochs=2,
        batch_size=4,
        learning_rate=1e-3,
        weight_decay=1e-4,
        seed=42,
        device="cpu",
        num_workers=0,
        early_stopping_patience=2,
        use_amp=False,
        pretrained=False,
        num_classes=3,
        enable_mlflow=False,
    )

    summary = train_pets_model(cfg)
    assert summary["num_classes"] == 3
    assert 1 <= summary["best_epoch"] <= 2
    assert (run_dir / "checkpoints" / "best.safetensors").is_file()
    assert (run_dir / "checkpoints" / "final.safetensors").is_file()
    assert (run_dir / "training_config.json").is_file()
    assert (run_dir / "class_to_idx.json").is_file()
    assert (run_dir / "history.json").is_file()
    assert (run_dir / "run_summary.json").is_file()

    # Verify contract artifacts deserialize cleanly with existing Milestone 2 contracts
    model_meta = ModelMetadata.from_json((run_dir / "model_metadata.json").read_bytes())
    assert model_meta.name == "oxford-pets-resnet18"
    assert model_meta.io_spec.outputs[0].shape == [-1, 3]

    best_artifact = ArtifactMetadata.from_json(
        (run_dir / "best_checkpoint_artifact.json").read_bytes()
    )
    assert best_artifact.relative_path == "checkpoints/best.safetensors"
    assert best_artifact.sha256 == summary["checkpoints"]["best"]["sha256"]
    assert verify_artifact(best_artifact, run_dir) == best_artifact.sha256

    preprocess_spec = PreprocessSpec.from_json((run_dir / "preprocess_spec.json").read_bytes())
    assert preprocess_spec.pipeline_name == "pets-resnet18-imagenet-224"

    history = json.loads((run_dir / "history.json").read_text(encoding="utf-8"))
    assert len(history) == 2
    assert "train_loss" in history[0]
    assert "val_accuracy" in history[0]


def test_training_loop_is_deterministic_with_same_seed(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _create_synthetic_pets_for_split(
        data_dir, num_classes=3, trainval_per_class=10, test_per_class=2
    )
    split_pets_dataset(data_dir, seed=42)

    base_kwargs = {
        "data_dir": data_dir,
        "epochs": 2,
        "batch_size": 4,
        "learning_rate": 1e-3,
        "seed": 77,
        "device": "cpu",
        "num_workers": 0,
        "use_amp": False,
        "pretrained": False,
        "num_classes": 3,
        "enable_mlflow": False,
    }
    sum_a = train_pets_model(TrainingConfig(run_dir=tmp_path / "run_a", **base_kwargs))
    sum_b = train_pets_model(TrainingConfig(run_dir=tmp_path / "run_b", **base_kwargs))

    assert sum_a["checkpoints"]["best"]["sha256"] == sum_b["checkpoints"]["best"]["sha256"]
    hist_a = json.loads((tmp_path / "run_a" / "history.json").read_text(encoding="utf-8"))
    hist_b = json.loads((tmp_path / "run_b" / "history.json").read_text(encoding="utf-8"))
    for ep_a, ep_b in zip(hist_a, hist_b, strict=True):
        assert ep_a["train_loss"] == pytest.approx(ep_b["train_loss"])
        assert ep_a["val_accuracy"] == pytest.approx(ep_b["val_accuracy"])


def test_early_stopping_and_num_classes_mismatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = tmp_path / "data"
    _create_synthetic_pets_for_split(
        data_dir, num_classes=3, trainval_per_class=10, test_per_class=2
    )
    split_pets_dataset(data_dir, seed=42)

    # num_classes mismatch fails explicitly
    with pytest.raises(TrainingError, match="Dataset has 3 classes"):
        train_pets_model(
            TrainingConfig(
                data_dir=data_dir,
                run_dir=tmp_path / "bad_classes",
                epochs=1,
                num_classes=37,
                pretrained=False,
                enable_mlflow=False,
            )
        )

    # Mock _run_epoch to emit constant val_accuracy=0.5 so patience=1 stops at epoch 2
    monkeypatch.setattr(
        "modelship.train.trainer._run_epoch",
        lambda **_kwargs: (1.0, 0.5),
    )
    run_dir = tmp_path / "early_stop"
    summary = train_pets_model(
        TrainingConfig(
            data_dir=data_dir,
            run_dir=run_dir,
            epochs=5,
            batch_size=4,
            early_stopping_patience=1,
            device="cpu",
            use_amp=False,
            pretrained=False,
            num_classes=3,
            enable_mlflow=False,
        )
    )
    history = json.loads((run_dir / "history.json").read_text(encoding="utf-8"))
    assert len(history) == 2
    assert summary["best_epoch"] == 1


def test_training_config_rejects_invalid_values() -> None:
    with pytest.raises(ValidationError):
        TrainingConfig(epochs=0)
    with pytest.raises(ValidationError):
        TrainingConfig(learning_rate=0.0)
    with pytest.raises(ValidationError):
        TrainingConfig(device="tpu")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        TrainingConfig(unknown_param=True)  # type: ignore[call-arg]


def test_training_with_mocked_mlflow_end_to_end(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_mlflow = MagicMock()
    fake_mlflow.start_run.return_value = SimpleNamespace(info=SimpleNamespace(run_id="mlflow-e2e"))
    monkeypatch.setitem(sys.modules, "mlflow", fake_mlflow)

    data_dir = tmp_path / "data"
    run_dir = tmp_path / "run_mlflow"
    _create_synthetic_pets_for_split(
        data_dir, num_classes=3, trainval_per_class=10, test_per_class=2
    )
    split_pets_dataset(data_dir, seed=42)

    summary = train_pets_model(
        TrainingConfig(
            data_dir=data_dir,
            run_dir=run_dir,
            epochs=1,
            batch_size=4,
            device="cpu",
            use_amp=False,
            pretrained=False,
            num_classes=3,
            enable_mlflow=True,
            mlflow_tracking_uri=f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}",
        )
    )
    assert summary["mlflow"]["available"] is True
    assert summary["mlflow"]["run_id"] == "mlflow-e2e"
    fake_mlflow.log_artifact.assert_any_call(
        str(run_dir / "checkpoints" / "best.safetensors"),
        artifact_path="checkpoints",
    )
    fake_mlflow.log_artifact.assert_any_call(
        str(run_dir / "preprocess_spec.json"),
        artifact_path="metadata",
    )


def test_train_model_supports_arbitrary_nn_module_and_dataset(tmp_path: Path) -> None:
    class TinyGrayscaleNet(torch.nn.Module):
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

    train_x = torch.randn(12, 1, 32, 32)
    train_y = torch.tensor([i % 4 for i in range(12)], dtype=torch.long)
    val_x = torch.randn(8, 1, 32, 32)
    val_y = torch.tensor([i % 4 for i in range(8)], dtype=torch.long)

    run_dir = tmp_path / "custom_injected_run"
    summary = train_model(
        TrainingConfig(
            run_dir=run_dir,
            model_name="tiny-grayscale-net",
            num_classes=4,
            in_channels=1,
            input_height=32,
            input_width=32,
            epochs=2,
            batch_size=4,
            device="cpu",
            use_amp=False,
            enable_mlflow=False,
        ),
        model=TinyGrayscaleNet(),
        train_dataset=torch.utils.data.TensorDataset(train_x, train_y),
        val_dataset=torch.utils.data.TensorDataset(val_x, val_y),
        class_names=["alpha", "beta", "gamma", "delta"],
    )

    assert summary["architecture"] == "tiny-grayscale-net"
    assert summary["num_classes"] == 4
    model_meta = ModelMetadata.from_json((run_dir / "model_metadata.json").read_bytes())
    assert model_meta.name == "tiny-grayscale-net"
    assert model_meta.io_spec.inputs[0].shape == [-1, 1, 32, 32]
    assert model_meta.io_spec.outputs[0].shape == [-1, 4]
    assert "eval_val" in summary
