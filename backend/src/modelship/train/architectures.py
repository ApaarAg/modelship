"""Modular PyTorch model architectures and parameter summaries for ModelShip."""

from collections.abc import Sequence
from typing import Any, Literal

import torch
import torch.nn as nn

from modelship.exceptions import TrainingError
from modelship.train.blocks import (
    ActivationName,
    ConvBlock,
    NormName,
    PoolName,
    ResidualBlock,
    init_weights,
    make_pool2d,
)
from modelship.train.model import build_resnet18_classifier

ArchitectureName = Literal[
    "resnet18",
    "custom_cnn",
    "deeper_cnn",
    "bn_dropout_cnn",
    "residual_cnn",
]

SUPPORTED_ARCHITECTURES: tuple[ArchitectureName, ...] = (
    "resnet18",
    "custom_cnn",
    "deeper_cnn",
    "bn_dropout_cnn",
    "residual_cnn",
)


def _make_classifier_head(
    in_features: int,
    num_classes: int,
    dropout: float,
) -> nn.Sequential:
    layers: list[nn.Module] = [nn.AdaptiveAvgPool2d((1, 1)), nn.Flatten()]
    if dropout > 0.0:
        layers.append(nn.Dropout(p=dropout))
    layers.append(nn.Linear(in_features, num_classes))
    return nn.Sequential(*layers)


class CustomCNN(nn.Module):
    """Baseline custom convolutional network built from scratch."""

    def __init__(
        self,
        *,
        num_classes: int = 37,
        in_channels: int = 3,
        base_channels: int = 32,
        num_blocks: int = 3,
        norm: NormName = "none",
        activation: ActivationName = "relu",
        pool_type: PoolName = "max",
        dropout: float = 0.0,
    ) -> None:
        super().__init__()
        if num_blocks < 1:
            raise TrainingError(f"num_blocks must be >= 1, got {num_blocks}.")

        layers: list[nn.Module] = []
        in_ch = in_channels
        out_ch = base_channels
        for idx in range(num_blocks):
            layers.append(
                ConvBlock(
                    in_ch,
                    out_ch,
                    norm=norm,
                    activation=activation,
                )
            )
            layers.append(make_pool2d(pool_type))
            in_ch = out_ch
            if idx < num_blocks - 1:
                out_ch = min(out_ch * 2, 512)

        self.features = nn.Sequential(*layers)
        self.classifier = _make_classifier_head(in_ch, num_classes, dropout)
        init_weights(self)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.classifier(self.features(x))


class DeeperCNN(nn.Module):
    """Multi-stage configurable CNN with multiple convolutional blocks per stage."""

    def __init__(
        self,
        *,
        num_classes: int = 37,
        in_channels: int = 3,
        stage_channels: Sequence[int] = (32, 64, 128, 256),
        blocks_per_stage: int = 2,
        norm: NormName = "batchnorm",
        activation: ActivationName = "relu",
        pool_type: PoolName = "max",
        dropout: float = 0.2,
    ) -> None:
        super().__init__()
        if not stage_channels or blocks_per_stage < 1:
            raise TrainingError("stage_channels must be non-empty and blocks_per_stage >= 1.")

        layers: list[nn.Module] = []
        in_ch = in_channels
        for out_ch in stage_channels:
            for _ in range(blocks_per_stage):
                layers.append(
                    ConvBlock(
                        in_ch,
                        out_ch,
                        norm=norm,
                        activation=activation,
                    )
                )
                in_ch = out_ch
            layers.append(make_pool2d(pool_type))

        self.features = nn.Sequential(*layers)
        self.classifier = _make_classifier_head(in_ch, num_classes, dropout)
        init_weights(self)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.classifier(self.features(x))


class BNDropoutCNN(nn.Module):
    """Regularized CNN combining BatchNorm/GroupNorm and 2D + 1D Dropout."""

    def __init__(
        self,
        *,
        num_classes: int = 37,
        in_channels: int = 3,
        stage_channels: Sequence[int] = (32, 64, 128, 256),
        blocks_per_stage: int = 2,
        norm: NormName = "batchnorm",
        activation: ActivationName = "relu",
        pool_type: PoolName = "max",
        dropout: float = 0.3,
    ) -> None:
        super().__init__()
        if not stage_channels or blocks_per_stage < 1:
            raise TrainingError("stage_channels must be non-empty and blocks_per_stage >= 1.")

        spatial_drop = min(dropout * 0.5, 0.25)
        layers: list[nn.Module] = []
        in_ch = in_channels
        for stage_idx, out_ch in enumerate(stage_channels):
            for block_idx in range(blocks_per_stage):
                use_spatial_drop = spatial_drop if (stage_idx > 0 and block_idx == 0) else 0.0
                layers.append(
                    ConvBlock(
                        in_ch,
                        out_ch,
                        norm=norm,
                        activation=activation,
                        dropout_2d=use_spatial_drop,
                    )
                )
                in_ch = out_ch
            layers.append(make_pool2d(pool_type))

        self.features = nn.Sequential(*layers)
        self.classifier = _make_classifier_head(in_ch, num_classes, dropout)
        init_weights(self)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.classifier(self.features(x))


class ResidualCNN(nn.Module):
    """Custom residual convolutional network built from ``ResidualBlock`` stages."""

    def __init__(
        self,
        *,
        num_classes: int = 37,
        in_channels: int = 3,
        stage_channels: Sequence[int] = (32, 64, 128, 256),
        blocks_per_stage: int = 2,
        norm: NormName = "batchnorm",
        activation: ActivationName = "relu",
        dropout: float = 0.2,
    ) -> None:
        super().__init__()
        if not stage_channels or blocks_per_stage < 1:
            raise TrainingError("stage_channels must be non-empty and blocks_per_stage >= 1.")

        stem_ch = stage_channels[0]
        self.stem = nn.Sequential(
            ConvBlock(
                in_channels,
                stem_ch,
                kernel_size=3,
                stride=2,
                padding=1,
                norm=norm,
                activation=activation,
            ),
            make_pool2d("max"),
        )

        stages: list[nn.Module] = []
        in_ch = stem_ch
        spatial_drop = min(dropout * 0.5, 0.2)
        for stage_idx, out_ch in enumerate(stage_channels):
            for block_idx in range(blocks_per_stage):
                stride = 2 if (stage_idx > 0 and block_idx == 0) else 1
                stages.append(
                    ResidualBlock(
                        in_ch,
                        out_ch,
                        stride=stride,
                        norm=norm,
                        activation=activation,
                        dropout_2d=spatial_drop if stage_idx > 0 else 0.0,
                    )
                )
                in_ch = out_ch

        self.stages = nn.Sequential(*stages)
        self.classifier = _make_classifier_head(in_ch, num_classes, dropout)
        init_weights(self)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = self.stem(x)
        x = self.stages(x)
        return self.classifier(x)


def _derive_stage_channels(
    base_channels: int,
    num_blocks: int,
    stage_channels: Sequence[int] | None,
) -> tuple[int, ...]:
    if stage_channels is not None:
        return tuple(stage_channels)
    count = max(2, min(num_blocks, 5))
    return tuple(min(base_channels * (2**idx), 512) for idx in range(count))


def build_architecture(
    architecture: ArchitectureName,
    *,
    num_classes: int = 37,
    in_channels: int = 3,
    pretrained: bool = False,
    base_channels: int = 32,
    num_blocks: int = 3,
    stage_channels: Sequence[int] | None = None,
    blocks_per_stage: int = 2,
    norm: NormName = "batchnorm",
    activation: ActivationName = "relu",
    pool_type: PoolName = "max",
    dropout: float = 0.2,
) -> nn.Module:
    """Instantiate one of the supported ModelShip architectures."""
    if num_classes < 2:
        raise TrainingError(f"num_classes must be >= 2, got {num_classes}.")
    if in_channels < 1:
        raise TrainingError(f"in_channels must be >= 1, got {in_channels}.")

    if architecture == "resnet18":
        if in_channels != 3:
            raise TrainingError(
                f"resnet18 requires in_channels=3, got {in_channels}.",
                details={"architecture": architecture, "in_channels": in_channels},
            )
        return build_resnet18_classifier(num_classes=num_classes, pretrained=pretrained)

    if pretrained:
        raise TrainingError(
            f"Pretrained weights are only supported for 'resnet18', not {architecture!r}.",
            details={"architecture": architecture},
        )

    if architecture == "custom_cnn":
        return CustomCNN(
            num_classes=num_classes,
            in_channels=in_channels,
            base_channels=base_channels,
            num_blocks=num_blocks,
            norm=norm,
            activation=activation,
            pool_type=pool_type,
            dropout=dropout,
        )

    stages = _derive_stage_channels(base_channels, num_blocks, stage_channels)

    if architecture == "deeper_cnn":
        return DeeperCNN(
            num_classes=num_classes,
            in_channels=in_channels,
            stage_channels=stages,
            blocks_per_stage=blocks_per_stage,
            norm=norm,
            activation=activation,
            pool_type=pool_type,
            dropout=dropout,
        )

    if architecture == "bn_dropout_cnn":
        return BNDropoutCNN(
            num_classes=num_classes,
            in_channels=in_channels,
            stage_channels=stages,
            blocks_per_stage=blocks_per_stage,
            norm=norm,
            activation=activation,
            pool_type=pool_type,
            dropout=dropout,
        )

    if architecture == "residual_cnn":
        return ResidualCNN(
            num_classes=num_classes,
            in_channels=in_channels,
            stage_channels=stages,
            blocks_per_stage=blocks_per_stage,
            norm=norm,
            activation=activation,
            dropout=dropout,
        )

    raise TrainingError(
        f"Unsupported architecture: {architecture!r}",
        details={"architecture": architecture, "supported": list(SUPPORTED_ARCHITECTURES)},
    )


def summarize_model(
    model: nn.Module,
    *,
    architecture: str = "custom",
    input_shape: tuple[int, int, int, int] = (1, 3, 224, 224),
) -> dict[str, Any]:
    """Compute parameter counts, approximate size in MB, and forward output shape."""
    total_params = sum(p.numel() for p in model.parameters())
    trainable_params = sum(p.numel() for p in model.parameters() if p.requires_grad)
    non_trainable_params = total_params - trainable_params

    param_bytes = sum(p.numel() * p.element_size() for p in model.parameters())
    buffer_bytes = sum(b.numel() * b.element_size() for b in model.buffers())
    approx_size_mb = (param_bytes + buffer_bytes) / (1024 * 1024)

    was_training = model.training
    model.eval()
    with torch.no_grad():
        sample = torch.zeros(input_shape, dtype=torch.float32)
        output_shape = list(model(sample).shape)
    model.train(was_training)

    return {
        "architecture": architecture,
        "total_params": total_params,
        "trainable_params": trainable_params,
        "non_trainable_params": non_trainable_params,
        "approx_size_mb": round(approx_size_mb, 3),
        "input_shape": list(input_shape),
        "output_shape": output_shape,
    }
