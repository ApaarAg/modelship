"""Reusable PyTorch building blocks and weight initialization for custom CNNs."""

from typing import Literal

import torch.nn as nn

ActivationName = Literal["relu", "gelu", "silu"]
NormName = Literal["batchnorm", "groupnorm", "none"]
PoolName = Literal["max", "avg"]


def make_activation(name: ActivationName) -> nn.Module:
    """Create an activation module by name."""
    if name == "relu":
        return nn.ReLU(inplace=True)
    if name == "gelu":
        return nn.GELU()
    if name == "silu":
        return nn.SiLU(inplace=True)
    raise ValueError(f"Unsupported activation: {name!r}")


def make_norm2d(name: NormName, num_features: int) -> nn.Module:
    """Create a 2D normalization module by name."""
    if name == "batchnorm":
        return nn.BatchNorm2d(num_features)
    if name == "groupnorm":
        for groups in (8, 4, 2, 1):
            if num_features % groups == 0:
                return nn.GroupNorm(groups, num_features)
        return nn.GroupNorm(1, num_features)
    if name == "none":
        return nn.Identity()
    raise ValueError(f"Unsupported normalization: {name!r}")


def make_pool2d(name: PoolName, kernel_size: int = 2, stride: int = 2) -> nn.Module:
    """Create a 2D downsampling pooling layer."""
    if name == "max":
        return nn.MaxPool2d(kernel_size=kernel_size, stride=stride)
    if name == "avg":
        return nn.AvgPool2d(kernel_size=kernel_size, stride=stride)
    raise ValueError(f"Unsupported pooling: {name!r}")


class ConvBlock(nn.Module):
    """Configurable Conv2d -> Norm -> Activation -> optional spatial Dropout2d block."""

    def __init__(
        self,
        in_channels: int,
        out_channels: int,
        *,
        kernel_size: int = 3,
        stride: int = 1,
        padding: int = 1,
        norm: NormName = "batchnorm",
        activation: ActivationName = "relu",
        dropout_2d: float = 0.0,
    ) -> None:
        super().__init__()
        layers: list[nn.Module] = [
            nn.Conv2d(
                in_channels,
                out_channels,
                kernel_size=kernel_size,
                stride=stride,
                padding=padding,
                bias=(norm == "none"),
            ),
            make_norm2d(norm, out_channels),
            make_activation(activation),
        ]
        if dropout_2d > 0.0:
            layers.append(nn.Dropout2d(p=dropout_2d))
        self.block = nn.Sequential(*layers)

    def forward(self, x):  # type: ignore[override]
        return self.block(x)


class ResidualBlock(nn.Module):
    """Two-layer residual block with optional downsampling projection shortcut."""

    def __init__(
        self,
        in_channels: int,
        out_channels: int,
        *,
        stride: int = 1,
        norm: NormName = "batchnorm",
        activation: ActivationName = "relu",
        dropout_2d: float = 0.0,
    ) -> None:
        super().__init__()
        use_bias = norm == "none"
        self.conv1 = nn.Conv2d(
            in_channels,
            out_channels,
            kernel_size=3,
            stride=stride,
            padding=1,
            bias=use_bias,
        )
        self.norm1 = make_norm2d(norm, out_channels)
        self.act1 = make_activation(activation)
        self.drop = nn.Dropout2d(p=dropout_2d) if dropout_2d > 0.0 else nn.Identity()
        self.conv2 = nn.Conv2d(
            out_channels,
            out_channels,
            kernel_size=3,
            stride=1,
            padding=1,
            bias=use_bias,
        )
        self.norm2 = make_norm2d(norm, out_channels)

        if stride != 1 or in_channels != out_channels:
            self.shortcut: nn.Module = nn.Sequential(
                nn.Conv2d(
                    in_channels,
                    out_channels,
                    kernel_size=1,
                    stride=stride,
                    bias=use_bias,
                ),
                make_norm2d(norm, out_channels),
            )
        else:
            self.shortcut = nn.Identity()

        self.act_out = make_activation(activation)

    def forward(self, x):  # type: ignore[override]
        identity = self.shortcut(x)
        out = self.conv1(x)
        out = self.norm1(out)
        out = self.act1(out)
        out = self.drop(out)
        out = self.conv2(out)
        out = self.norm2(out)
        out = out + identity
        return self.act_out(out)


def init_weights(module: nn.Module) -> None:
    """Apply Kaiming initialization for convolutions and Xavier for linear layers."""
    for child in module.modules():
        if isinstance(child, nn.Conv2d):
            nn.init.kaiming_normal_(child.weight, mode="fan_out", nonlinearity="relu")
            if child.bias is not None:
                nn.init.zeros_(child.bias)
        elif isinstance(child, (nn.BatchNorm2d, nn.GroupNorm)):
            if child.weight is not None:
                nn.init.ones_(child.weight)
            if child.bias is not None:
                nn.init.zeros_(child.bias)
        elif isinstance(child, nn.Linear):
            nn.init.xavier_uniform_(child.weight)
            if child.bias is not None:
                nn.init.zeros_(child.bias)
