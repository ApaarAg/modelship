"""Tests for PetsManifestDataset and manifest loading."""

import json
from pathlib import Path

import pytest
from torch.utils.data import DataLoader

from modelship.data.split import split_pets_dataset
from modelship.exceptions import TrainingError
from modelship.preprocess.transforms import build_eval_transforms
from modelship.train.dataset import PetsManifestDataset, build_class_to_idx, load_split_samples
from modelship.train.reproducibility import make_generator, seed_worker
from tests.test_data_split_validate import _create_synthetic_pets_for_split


def test_dataset_loads_train_val_gate_and_blocks_locked_test(tmp_path: Path) -> None:
    _create_synthetic_pets_for_split(
        tmp_path, num_classes=3, trainval_per_class=10, test_per_class=2
    )
    split_pets_dataset(tmp_path, seed=42)

    train_ds = PetsManifestDataset(
        data_dir=tmp_path,
        split="train",
        transform=build_eval_transforms(),
    )
    val_ds = PetsManifestDataset(
        data_dir=tmp_path,
        split="val",
        transform=build_eval_transforms(),
        class_to_idx=train_ds.class_to_idx,
    )
    gate_ds = PetsManifestDataset(
        data_dir=tmp_path,
        split="gate",
        transform=build_eval_transforms(),
        class_to_idx=train_ds.class_to_idx,
    )

    assert len(train_ds) == 18
    assert len(val_ds) == 6
    assert len(gate_ds) == 6
    assert train_ds.class_to_idx == {"Class_A": 0, "Class_B": 1, "Class_C": 2}
    assert len(train_ds.manifest_sha256) == 64

    tensor, label = train_ds[0]
    assert tensor.shape == (3, 224, 224)
    assert label in (0, 1, 2)

    with pytest.raises(TrainingError, match="Invalid split 'test'"):
        PetsManifestDataset(data_dir=tmp_path, split="test")  # type: ignore[arg-type]

    with pytest.raises(TrainingError, match="locked 'test' split"):
        load_split_samples(tmp_path / "pets" / "splits" / "test.json")


def test_dataset_detects_missing_or_corrupted_images(tmp_path: Path) -> None:
    _create_synthetic_pets_for_split(
        tmp_path, num_classes=2, trainval_per_class=10, test_per_class=2
    )
    split_pets_dataset(tmp_path, seed=42)

    train_manifest = tmp_path / "pets" / "splits" / "train.json"
    samples = json.loads(train_manifest.read_text(encoding="utf-8"))["samples"]
    first_rel = samples[0]["relative_path"]
    first_file = tmp_path / "pets" / "extracted" / first_rel

    # Corrupt file -> caught on __getitem__
    first_file.write_bytes(b"corrupt")
    ds = PetsManifestDataset(data_dir=tmp_path, split="train", transform=build_eval_transforms())
    with pytest.raises(TrainingError, match="Corrupted or unreadable"):
        _ = ds[0]

    # Missing file -> caught on __init__ when validate_paths=True
    first_file.unlink()
    with pytest.raises(TrainingError, match="Missing image file"):
        PetsManifestDataset(data_dir=tmp_path, split="train", validate_paths=True)


def test_build_class_to_idx_rejects_empty() -> None:
    with pytest.raises(TrainingError, match="empty manifest"):
        build_class_to_idx([])


def test_windows_dataloader_spawn_workers(tmp_path: Path) -> None:
    _create_synthetic_pets_for_split(
        tmp_path, num_classes=2, trainval_per_class=10, test_per_class=2
    )
    split_pets_dataset(tmp_path, seed=42)

    ds = PetsManifestDataset(
        data_dir=tmp_path,
        split="train",
        transform=build_eval_transforms(),
    )
    loader = DataLoader(
        ds,
        batch_size=4,
        shuffle=True,
        num_workers=2,
        worker_init_fn=seed_worker,
        generator=make_generator(42),
    )
    batches = list(loader)
    assert sum(labels.size(0) for _, labels in batches) == len(ds)
