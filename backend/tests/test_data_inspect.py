"""Tests for synthetic dataset inspection, duplicate detection, and quarantine."""

from pathlib import Path

import pytest
from PIL import Image

from modelship.data.inspect import inspect_pets_dataset, parse_annotation_file
from modelship.exceptions import DataPipelineError


def _create_rgb_jpeg(
    path: Path, color: tuple[int, int, int], size: tuple[int, int] = (32, 32)
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", size, color=color)
    img.save(path, format="JPEG")


def test_parse_annotation_file_flags_invalid_lines(tmp_path: Path) -> None:
    ann_file = tmp_path / "list.txt"
    ann_file.write_text(
        "# comment line\nAbyssinian_1 1 1 1\nbadformat\nbad-id 1 1 1\nBengal_2 99 1 1\n",
        encoding="utf-8",
    )

    valid, invalid = parse_annotation_file(ann_file)
    assert len(valid) == 1
    assert valid[0].class_name == "Abyssinian"
    assert len(invalid) == 3


def test_inspect_pets_dataset_detects_corrupt_missing_and_duplicates(tmp_path: Path) -> None:
    extracted = tmp_path / "pets" / "extracted"
    images_dir = extracted / "images"
    ann_dir = extracted / "annotations"
    ann_dir.mkdir(parents=True)

    _create_rgb_jpeg(images_dir / "Abyssinian_1.jpg", (255, 0, 0), size=(32, 32))
    # Identical content to Abyssinian_1.jpg to trigger duplicate detection
    _create_rgb_jpeg(images_dir / "Abyssinian_2.jpg", (255, 0, 0), size=(32, 32))
    _create_rgb_jpeg(images_dir / "Bengal_1.jpg", (0, 255, 0), size=(64, 48))

    # Corrupted image file
    (images_dir / "Bengal_2.jpg").write_bytes(b"not-a-valid-jpeg")
    # Unreferenced file
    (images_dir / "extra.mat").write_bytes(b"mat")

    (ann_dir / "list.txt").write_text(
        "Abyssinian_1 1 1 1\nAbyssinian_2 1 1 1\nBengal_1 6 1 2\nBengal_2 6 1 2\nMissing_1 2 2 1\n",
        encoding="utf-8",
    )

    report = inspect_pets_dataset(tmp_path, quarantine_invalid=True)

    assert report["total_annotated"] == 5
    assert report["total_valid_images"] == 3
    assert report["num_classes"] == 2
    assert report["images_per_class"] == {"Abyssinian": 2, "Bengal": 1}
    assert report["missing_images"] == ["Missing_1.jpg"]
    assert len(report["corrupted_images"]) == 1
    assert report["corrupted_images"][0]["filename"] == "Bengal_2.jpg"
    assert len(report["quarantined_files"]) == 1
    assert not (images_dir / "Bengal_2.jpg").exists()
    assert (tmp_path / "pets" / "quarantine" / "Bengal_2.jpg").is_file()
    assert report["unreferenced_files"] == ["extra.mat"]
    assert report["image_formats"] == {"JPEG": 3}
    assert report["dimension_summary"]["min_width"] == 32
    assert report["dimension_summary"]["max_width"] == 64
    assert len(report["duplicate_content_groups"]) == 1
    assert Path(report["report_path"]).is_file()


def test_inspect_raises_when_extracted_dir_missing(tmp_path: Path) -> None:
    with pytest.raises(DataPipelineError, match="Extracted dataset directories not found"):
        inspect_pets_dataset(tmp_path)
