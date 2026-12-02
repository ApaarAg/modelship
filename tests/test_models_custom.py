"""Tests for custom PyTorch architectures, forward/backward passes, and gradient flow."""

import pytest
import torch

from modelship.exceptions import TrainingError
from modelship.train.architectures import (
    SUPPORTED_ARCHITECTURES,
    build_architecture,
    summarize_model,
)


@pytest.mark.parametrize("arch", SUPPORTED_ARCHITECTURES)
def test_all_architectures_forward_backward_and_gradient_flow(arch: str) -> None:
    model = build_architecture(
        arch,  # type: ignore[arg-type]
        num_classes=37,
        pretrained=False,
        base_channels=16,
        num_blocks=3,
        blocks_per_stage=1,
        dropout=0.1,
    )
    model.train()
    x = torch.randn(2, 3, 224, 224)
    targets = torch.tensor([0, 36], dtype=torch.long)

    logits = model(x)
    assert logits.shape == (2, 37)

    loss = torch.nn.CrossEntropyLoss()(logits, targets)
    loss.backward()

    grad_norms = [
        p.grad.abs().sum().item()
        for p in model.parameters()
        if p.requires_grad and p.grad is not None
    ]
    assert len(grad_norms) > 0
    assert any(g > 0.0 for g in grad_norms)


@pytest.mark.parametrize("norm", ["batchnorm", "groupnorm", "none"])
@pytest.mark.parametrize("activation", ["relu", "gelu", "silu"])
def test_custom_cnn_norm_and_activation_variants(norm: str, activation: str) -> None:
    model = build_architecture(
        "custom_cnn",
        num_classes=5,
        base_channels=12,
        num_blocks=2,
        norm=norm,  # type: ignore[arg-type]
        activation=activation,  # type: ignore[arg-type]
    )
    out = model(torch.randn(2, 3, 224, 224))
    assert out.shape == (2, 5)


def test_summarize_model_reports_params_and_size() -> None:
    model = build_architecture("residual_cnn", num_classes=37, base_channels=16, blocks_per_stage=1)
    summary = summarize_model(model, architecture="residual_cnn")
    assert summary["architecture"] == "residual_cnn"
    assert summary["total_params"] > 0
    assert summary["trainable_params"] == summary["total_params"]
    assert summary["approx_size_mb"] > 0.0
    assert summary["output_shape"] == [1, 37]


def test_build_architecture_rejects_pretrained_on_custom_cnn() -> None:
    with pytest.raises(TrainingError, match="Pretrained weights are only supported"):
        build_architecture("custom_cnn", num_classes=37, pretrained=True)


def test_custom_in_channels_and_stage_count() -> None:
    model = build_architecture(
        "residual_cnn",
        num_classes=4,
        in_channels=1,
        base_channels=16,
        num_blocks=2,
        blocks_per_stage=1,
    )
    out = model(torch.randn(2, 1, 64, 64))
    assert out.shape == (2, 4)

    summary = summarize_model(model, architecture="residual_cnn", input_shape=(1, 1, 64, 64))
    assert summary["input_shape"] == [1, 1, 64, 64]
    assert summary["output_shape"] == [1, 4]
