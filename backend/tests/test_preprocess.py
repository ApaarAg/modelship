"""Tests for image preprocessing, EXIF handling, and PreprocessSpec."""

from pathlib import Path

import pytest
import torch
from PIL import Image

from modelship.exceptions import TrainingError
from modelship.preprocess.transforms import (
    build_eval_transforms,
    build_preprocess_spec,
    build_train_transforms,
    load_rgb_image,
)


def test_load_rgb_image_applies_exif_and_converts_rgba_to_rgb(tmp_path: Path) -> None:
    img_path = tmp_path / "exif_rgba.png"
    # Create a 20x10 RGBA image with EXIF Orientation=6 (90 deg CW -> becomes 10x20)
    img = Image.new("RGBA", (20, 10), color=(255, 0, 0, 128))
    exif = Image.Exif()
    exif[274] = 6  # Orientation tag
    img.save(img_path, format="PNG", exif=exif)

    loaded = load_rgb_image(img_path)
    assert loaded.mode == "RGB"
    assert loaded.size == (10, 20)


def test_load_rgb_image_raises_on_missing_or_corrupt(tmp_path: Path) -> None:
    with pytest.raises(TrainingError, match="Image file not found"):
        load_rgb_image(tmp_path / "missing.jpg")

    corrupt = tmp_path / "corrupt.jpg"
    corrupt.write_bytes(b"not-an-image")
    with pytest.raises(TrainingError, match="Corrupted or unreadable"):
        load_rgb_image(corrupt)


def test_train_and_eval_transforms_output_224_tensors() -> None:
    img = Image.new("RGB", (320, 240), color=(100, 150, 200))
    train_tensor = build_train_transforms()(img)
    eval_tensor = build_eval_transforms()(img)

    assert isinstance(train_tensor, torch.Tensor)
    assert train_tensor.shape == (3, 224, 224)
    assert eval_tensor.shape == (3, 224, 224)


def test_build_preprocess_spec_is_canonical_json_serializable() -> None:
    spec = build_preprocess_spec()
    raw = spec.to_canonical_json()
    assert "pets-resnet18-imagenet-224" in raw
    assert "256" in raw
    assert "224" in raw
