"""Tests for deterministic stratified splitting, validation, and leakage detection."""

import json
from pathlib import Path

import pytest
from PIL import Image

from modelship.data.split import split_pets_dataset
from modelship.data.status import get_pets_status
from modelship.data.validate import validate_pets_dataset
from modelship.exceptions import DataValidationError


def _create_synthetic_pets_for_split(
    base_dir: Path,
    *,
    num_classes: int = 2,
    trainval_per_class: int = 20,
    test_per_class: int = 5,
) -> None:
    extracted = base_dir / "pets" / "extracted"
    images_dir = extracted / "images"
    ann_dir = extracted / "annotations"
    images_dir.mkdir(parents=True, exist_ok=True)
    ann_dir.mkdir(parents=True, exist_ok=True)

    trainval_lines: list[str] = []
    test_lines: list[str] = []

    class_names = [f"Class_{chr(65 + idx)}" for idx in range(num_classes)]
    # Note: extract_class_name expects letters/underscores followed by _digits
    for class_idx, class_name in enumerate(class_names, start=1):
        for i in range(1, trainval_per_class + 1):
            img_id = f"{class_name}_{i}"
            img = Image.new("RGB", (16, 16), color=(class_idx * 30 % 255, i * 10 % 255, 50))
            img.save(images_dir / f"{img_id}.jpg", format="JPEG")
            trainval_lines.append(f"{img_id} {class_idx} 1 {class_idx}")

        for j in range(1, test_per_class + 1):
            img_id = f"{class_name}_{100 + j}"
            img = Image.new("RGB", (16, 16), color=(class_idx * 30 % 255, 200, j * 15 % 255))
            img.save(images_dir / f"{img_id}.jpg", format="JPEG")
            test_lines.append(f"{img_id} {class_idx} 1 {class_idx}")

    (ann_dir / "trainval.txt").write_text("\n".join(trainval_lines) + "\n", encoding="utf-8")
    (ann_dir / "test.txt").write_text("\n".join(test_lines) + "\n", encoding="utf-8")
    (ann_dir / "list.txt").write_text(
        "\n".join(trainval_lines + test_lines) + "\n",
        encoding="utf-8",
    )


def test_deterministic_stratified_splitting(tmp_path: Path) -> None:
    _create_synthetic_pets_for_split(
        tmp_path, num_classes=2, trainval_per_class=20, test_per_class=4
    )

    summary1 = split_pets_dataset(tmp_path, seed=42)
    train_bytes_1 = (tmp_path / "pets" / "splits" / "train.json").read_bytes()

    summary2 = split_pets_dataset(tmp_path, seed=42)
    train_bytes_2 = (tmp_path / "pets" / "splits" / "train.json").read_bytes()

    assert train_bytes_1 == train_bytes_2
    assert summary1["counts"] == {"train": 26, "val": 6, "gate": 8, "test": 8}
    assert summary2["counts"] == summary1["counts"]

    # Stratification: each of the 2 classes has 13 train, 3 val, 4 gate
    assert summary1["class_distributions"]["train"] == {"Class_A": 13, "Class_B": 13}
    assert summary1["class_distributions"]["val"] == {"Class_A": 3, "Class_B": 3}
    assert summary1["class_distributions"]["gate"] == {"Class_A": 4, "Class_B": 4}

    report = validate_pets_dataset(tmp_path, expected_classes=2)
    assert report["passed"] is True

    status = get_pets_status(tmp_path)
    assert status["extracted_ready"] is True
    assert status["splits"] == {"train": 26, "val": 6, "gate": 8, "test": 8}
    assert status["validation"]["passed"] is True


def test_validate_detects_split_leakage(tmp_path: Path) -> None:
    _create_synthetic_pets_for_split(
        tmp_path, num_classes=2, trainval_per_class=20, test_per_class=4
    )
    split_pets_dataset(tmp_path, seed=42)

    train_path = tmp_path / "pets" / "splits" / "train.json"
    val_path = tmp_path / "pets" / "splits" / "val.json"
    train_data = json.loads(train_path.read_text(encoding="utf-8"))
    val_data = json.loads(val_path.read_text(encoding="utf-8"))

    # Inject a sample from train into val to simulate split leakage
    val_data["samples"].append(train_data["samples"][0])
    val_data["count"] = len(val_data["samples"])
    val_path.write_text(json.dumps(val_data), encoding="utf-8")

    with pytest.raises(DataValidationError, match="Split leakage"):
        validate_pets_dataset(tmp_path, expected_classes=2)


def test_validate_detects_corrupted_image_and_missing_manifest(tmp_path: Path) -> None:
    _create_synthetic_pets_for_split(
        tmp_path, num_classes=2, trainval_per_class=20, test_per_class=4
    )
    split_pets_dataset(tmp_path, seed=42)

    # Corrupt an image referenced by train.json (keep size/hash test or replace file)
    train_data = json.loads(
        (tmp_path / "pets" / "splits" / "train.json").read_text(encoding="utf-8")
    )
    first_rel = train_data["samples"][0]["relative_path"]
    (tmp_path / "pets" / "extracted" / first_rel).write_bytes(b"corrupt")

    with pytest.raises(DataValidationError, match="Dataset validation failed"):
        validate_pets_dataset(tmp_path, expected_classes=2)

    # Missing manifest
    (tmp_path / "pets" / "splits" / "gate.json").unlink()
    with pytest.raises(DataValidationError, match="Missing split manifest"):
        validate_pets_dataset(tmp_path, expected_classes=2)
