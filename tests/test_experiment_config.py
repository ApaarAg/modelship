"""Tests for ExperimentConfig / TrainingConfig validation and augmentation levels."""

import pytest
import torch
from PIL import Image
from pydantic import ValidationError

from modelship.preprocess.transforms import build_preprocess_spec, build_train_transforms
from modelship.train.config import ExperimentConfig, TrainingConfig


def test_experiment_config_defaults_and_pretrained_resolution() -> None:
    resnet_cfg = ExperimentConfig()
    assert resnet_cfg.architecture == "resnet18"
    assert resnet_cfg.resolved_pretrained is True

    custom_cfg = TrainingConfig(architecture="custom_cnn")
    assert custom_cfg.resolved_pretrained is False


def test_experiment_config_rejects_invalid_combinations() -> None:
    with pytest.raises(ValidationError, match="only supported for 'resnet18'"):
        ExperimentConfig(architecture="custom_cnn", pretrained=True)

    with pytest.raises(ValidationError, match="bn_dropout_cnn requires normalization"):
        ExperimentConfig(architecture="bn_dropout_cnn", norm="none")

    with pytest.raises(ValidationError, match="stage_channels must contain between 1 and 5"):
        ExperimentConfig(architecture="deeper_cnn", stage_channels=[])

    with pytest.raises(ValidationError, match="stage_channels"):
        ExperimentConfig(architecture="deeper_cnn", stage_channels=[4, 16])

    with pytest.raises(ValidationError):
        ExperimentConfig(dropout=1.0)

    with pytest.raises(ValidationError):
        ExperimentConfig(optimizer="rmsprop")  # type: ignore[arg-type]


@pytest.mark.parametrize("level", ["none", "standard", "strong"])
def test_augmentation_levels_produce_valid_tensors_and_specs(level: str) -> None:
    img = Image.new("RGB", (300, 260), color=(40, 120, 200))
    tensor = build_train_transforms(augmentation=level)(img)  # type: ignore[arg-type]
    assert isinstance(tensor, torch.Tensor)
    assert tensor.shape == (3, 224, 224)

    spec = build_preprocess_spec(augmentation=level)  # type: ignore[arg-type]
    assert level in spec.to_canonical_json()
