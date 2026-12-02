"""ResNet18 model builder and device resolution for Oxford-IIIT Pets."""

from typing import Literal

import torch
import torch.nn as nn
from torchvision.models import ResNet18_Weights, resnet18

from modelship.exceptions import TrainingError

DeviceOption = Literal["auto", "cpu", "cuda"]


def resolve_device(device: DeviceOption = "auto") -> torch.device:
    """Resolve the PyTorch execution device (``cuda`` when available under ``auto``)."""
    if device == "auto":
        return torch.device("cuda" if torch.cuda.is_available() else "cpu")
    if device == "cuda":
        if not torch.cuda.is_available():
            raise TrainingError(
                "CUDA device was explicitly requested, but CUDA is not available.",
                details={"requested_device": device},
            )
        return torch.device("cuda")
    if device == "cpu":
        return torch.device("cpu")
    raise TrainingError(f"Unsupported device option: {device!r}", details={"device": device})


def build_resnet18_classifier(
    *,
    num_classes: int = 37,
    pretrained: bool = True,
) -> nn.Module:
    """Build a ResNet18 classifier with a replaced final linear head."""
    if num_classes < 2:
        raise TrainingError(
            f"num_classes must be >= 2, got {num_classes}.",
            details={"num_classes": num_classes},
        )

    weights = ResNet18_Weights.IMAGENET1K_V1 if pretrained else None
    model = resnet18(weights=weights)
    in_features = model.fc.in_features
    model.fc = nn.Linear(in_features, num_classes)
    return model
