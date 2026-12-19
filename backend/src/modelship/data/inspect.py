"""Oxford-IIIT Pets dataset inspection, duplicate detection, and quarantine."""

import json
import re
import shutil
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError

from modelship.data.sources import PETS_EXPECTED_CLASS_COUNT
from modelship.exceptions import DataPipelineError
from modelship.hashing import hash_file

_IMAGE_ID_RE = re.compile(r"^(?P<class_name>[A-Za-z_]+)_(?P<index>\d+)$")


@dataclass(frozen=True, slots=True)
class AnnotationRecord:
    """Parsed row from an Oxford-IIIT Pets annotation file."""

    image_id: str
    class_id: int
    species: int
    breed_id: int
    class_name: str


def extract_class_name(image_id: str) -> str | None:
    """Extract normalized class name from an Oxford-IIIT Pets image ID."""
    match = _IMAGE_ID_RE.match(image_id.strip())
    if not match:
        return None
    return match.group("class_name")


def parse_annotation_file(
    path: Path | str,
) -> tuple[list[AnnotationRecord], list[dict[str, str]]]:
    """Parse an Oxford-IIIT Pets annotation file (e.g., ``list.txt`` or ``trainval.txt``).

    Returns:
        Tuple of ``(valid_records, invalid_entries)``.
    """
    ann_path = Path(path)
    if not ann_path.is_file():
        raise DataPipelineError(
            f"Annotation file not found: {ann_path}",
            details={"path": str(ann_path)},
        )

    valid_records: list[AnnotationRecord] = []
    invalid_entries: list[dict[str, str]] = []

    for line_no, raw_line in enumerate(ann_path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        parts = stripped.split()
        if len(parts) != 4:
            invalid_entries.append(
                {
                    "file": ann_path.name,
                    "line": str(line_no),
                    "raw": stripped,
                    "reason": "Expected 4 whitespace-separated columns.",
                }
            )
            continue

        image_id, class_str, species_str, breed_str = parts
        class_name = extract_class_name(image_id)
        if class_name is None:
            invalid_entries.append(
                {
                    "file": ann_path.name,
                    "line": str(line_no),
                    "raw": stripped,
                    "reason": f"Invalid image_id format: {image_id!r}",
                }
            )
            continue

        try:
            class_id = int(class_str)
            species = int(species_str)
            breed_id = int(breed_str)
        except ValueError:
            invalid_entries.append(
                {
                    "file": ann_path.name,
                    "line": str(line_no),
                    "raw": stripped,
                    "reason": "Non-integer class/species/breed ID.",
                }
            )
            continue

        if (
            not (1 <= class_id <= PETS_EXPECTED_CLASS_COUNT)
            or species not in (1, 2)
            or breed_id < 1
        ):
            invalid_entries.append(
                {
                    "file": ann_path.name,
                    "line": str(line_no),
                    "raw": stripped,
                    "reason": "Out-of-range class_id, species, or breed_id.",
                }
            )
            continue

        valid_records.append(
            AnnotationRecord(
                image_id=image_id,
                class_id=class_id,
                species=species,
                breed_id=breed_id,
                class_name=class_name,
            )
        )

    return valid_records, invalid_entries


def _quarantine_file(
    src_path: Path,
    quarantine_dir: Path,
    reason: str,
) -> dict[str, str]:
    """Move an invalid or corrupted file into ``quarantine_dir``."""
    quarantine_dir.mkdir(parents=True, exist_ok=True)
    dest_path = quarantine_dir / src_path.name
    if dest_path.exists():
        stem = src_path.stem
        suffix = src_path.suffix
        counter = 1
        while (quarantine_dir / f"{stem}_{counter}{suffix}").exists():
            counter += 1
        dest_path = quarantine_dir / f"{stem}_{counter}{suffix}"

    shutil.move(str(src_path), str(dest_path))
    return {
        "original_path": src_path.name,
        "quarantined_path": str(dest_path),
        "reason": reason,
    }


def inspect_pets_dataset(
    data_dir: Path | str,
    *,
    quarantine_invalid: bool = True,
) -> dict[str, Any]:
    """Inspect extracted Oxford-IIIT Pets images and annotations and write a JSON report."""
    pets_root = Path(data_dir) / "pets"
    extracted_dir = pets_root / "extracted"
    images_dir = extracted_dir / "images"
    annotations_dir = extracted_dir / "annotations"
    quarantine_dir = pets_root / "quarantine"
    reports_dir = pets_root / "reports"

    if not images_dir.is_dir() or not annotations_dir.is_dir():
        raise DataPipelineError(
            "Extracted dataset directories not found. Run 'mship data pull' first.",
            details={"images_dir": str(images_dir), "annotations_dir": str(annotations_dir)},
        )

    records, invalid_annotations = parse_annotation_file(annotations_dir / "list.txt")

    images_per_class: Counter[str] = Counter()
    image_formats: Counter[str] = Counter()
    widths: list[int] = []
    heights: list[int] = []
    unique_dimensions: set[tuple[int, int]] = set()
    content_hashes: dict[str, list[str]] = defaultdict(list)

    missing_images: list[str] = []
    corrupted_images: list[dict[str, str]] = []
    quarantined_files: list[dict[str, str]] = []
    expected_filenames: set[str] = set()
    valid_count = 0

    for record in records:
        filename = f"{record.image_id}.jpg"
        expected_filenames.add(filename)
        img_path = images_dir / filename

        if not img_path.is_file():
            missing_images.append(filename)
            continue

        try:
            with Image.open(img_path) as img:
                img.verify()
            with Image.open(img_path) as img:
                width, height = img.size
                fmt = (img.format or "UNKNOWN").upper()
        except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
            reason = f"Corrupted or unreadable image: {exc}"
            corrupted_images.append({"filename": filename, "reason": reason})
            if quarantine_invalid:
                quarantined_files.append(_quarantine_file(img_path, quarantine_dir, reason))
            continue

        valid_count += 1
        images_per_class[record.class_name] += 1
        image_formats[fmt] += 1
        widths.append(width)
        heights.append(height)
        unique_dimensions.add((width, height))
        digest = hash_file(img_path)
        content_hashes[digest].append(f"images/{filename}")

    unreferenced_files: list[str] = []
    for entry in sorted(images_dir.iterdir()):
        if entry.is_file() and entry.name not in expected_filenames:
            unreferenced_files.append(entry.name)

    duplicate_content_groups = [
        {"sha256": sha, "paths": sorted(paths)}
        for sha, paths in sorted(content_hashes.items())
        if len(paths) > 1
    ]

    dimension_summary = {
        "min_width": min(widths) if widths else 0,
        "max_width": max(widths) if widths else 0,
        "min_height": min(heights) if heights else 0,
        "max_height": max(heights) if heights else 0,
        "unique_dimensions_count": len(unique_dimensions),
    }

    reports_dir.mkdir(parents=True, exist_ok=True)
    report_path = reports_dir / "inspection.json"

    report: dict[str, Any] = {
        "dataset": "oxford-iiit-pets",
        "total_annotated": len(records),
        "total_valid_images": valid_count,
        "num_classes": len(images_per_class),
        "images_per_class": dict(sorted(images_per_class.items())),
        "missing_images": sorted(missing_images),
        "corrupted_images": corrupted_images,
        "invalid_annotations": invalid_annotations,
        "unreferenced_files": unreferenced_files,
        "image_formats": dict(sorted(image_formats.items())),
        "dimension_summary": dimension_summary,
        "duplicate_content_groups": duplicate_content_groups,
        "quarantined_files": quarantined_files,
        "report_path": str(report_path),
    }

    report_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    if quarantined_files:
        quarantine_manifest = quarantine_dir / "quarantine_manifest.json"
        quarantine_manifest.write_text(
            json.dumps(quarantined_files, indent=2, sort_keys=True),
            encoding="utf-8",
        )

    return report
