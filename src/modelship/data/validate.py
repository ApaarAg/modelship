"""Comprehensive data and split manifest validation for Oxford-IIIT Pets."""

import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError

from modelship.data.sources import PETS_EXPECTED_CLASS_COUNT
from modelship.exceptions import ArtifactIntegrityError, DataValidationError
from modelship.hashing import verify_file_hash

EXPECTED_SPLITS = ("train", "val", "gate", "test")


def _load_split_manifest(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise DataValidationError(
            f"Missing split manifest: {path}",
            details={"path": str(path)},
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DataValidationError(
            f"Invalid split manifest JSON at {path}: {exc}",
            details={"path": str(path)},
        ) from exc

    if not isinstance(data, dict) or not isinstance(data.get("samples"), list):
        raise DataValidationError(
            f"Malformed split manifest structure in {path}.",
            details={"path": str(path)},
        )
    return data


def validate_pets_dataset(
    data_dir: Path | str,
    *,
    expected_classes: int = PETS_EXPECTED_CLASS_COUNT,
    max_imbalance_ratio: float = 5.0,
) -> dict[str, Any]:
    """Run all integrity, leakage, label, corruption, and balance checks.

    Raises:
        DataValidationError: If any critical validation check fails.
    """
    pets_root = Path(data_dir) / "pets"
    extracted_dir = pets_root / "extracted"
    splits_dir = pets_root / "splits"
    reports_dir = pets_root / "reports"

    errors: list[str] = []
    warnings: list[str] = []

    manifests: dict[str, dict[str, Any]] = {}
    for split_name in EXPECTED_SPLITS:
        manifests[split_name] = _load_split_manifest(splits_dir / f"{split_name}.json")

    seen_paths_global: dict[str, str] = {}
    seen_hashes_global: dict[str, list[tuple[str, str]]] = defaultdict(list)
    split_counts: dict[str, int] = {}
    all_classes: set[str] = set()

    for split_name, manifest in manifests.items():
        samples = manifest["samples"]
        if manifest.get("count") != len(samples):
            errors.append(
                f"{split_name}.json count mismatch: declared {manifest.get('count')}, "
                f"actual {len(samples)}."
            )
        split_counts[split_name] = len(samples)

        seen_in_split: set[str] = set()
        class_counts: Counter[str] = Counter()

        for idx, sample in enumerate(samples):
            if not isinstance(sample, dict):
                errors.append(f"{split_name}[{idx}] is not a JSON object.")
                continue

            rel_path = sample.get("relative_path")
            class_id = sample.get("class_id")
            class_name = sample.get("class_name")
            expected_sha = sample.get("sha256")
            expected_size = sample.get("size_bytes")

            if (
                not isinstance(rel_path, str)
                or not rel_path
                or not isinstance(class_name, str)
                or not class_name
                or not isinstance(class_id, int)
                or not (1 <= class_id <= expected_classes)
            ):
                errors.append(f"{split_name}[{idx}] has invalid metadata or class label.")
                continue

            all_classes.add(class_name)
            class_counts[class_name] += 1

            if rel_path in seen_in_split:
                errors.append(f"Duplicate path in {split_name}: {rel_path}")
                continue
            seen_in_split.add(rel_path)

            if rel_path in seen_paths_global:
                errors.append(
                    f"Split leakage (path overlap) for {rel_path}: "
                    f"{seen_paths_global[rel_path]} vs {split_name}"
                )
            else:
                seen_paths_global[rel_path] = split_name

            img_path = (extracted_dir / rel_path).resolve()
            if not img_path.is_relative_to(extracted_dir.resolve()):
                errors.append(f"Unsafe path in {split_name}: {rel_path}")
                continue

            if not img_path.is_file():
                errors.append(f"Missing file in {split_name}: {rel_path}")
                continue

            if img_path.stat().st_size != expected_size:
                errors.append(f"File size mismatch in {split_name} for {rel_path}")
                continue

            try:
                actual_sha = verify_file_hash(img_path, str(expected_sha))
            except ArtifactIntegrityError as exc:
                errors.append(f"Checksum failure in {split_name} for {rel_path}: {exc.message}")
                continue

            seen_hashes_global[actual_sha].append((split_name, rel_path))

            try:
                with Image.open(img_path) as img:
                    img.verify()
            except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
                errors.append(f"Corrupted image in {split_name} ({rel_path}): {exc}")

        if class_counts:
            min_c = min(class_counts.values())
            max_c = max(class_counts.values())
            if min_c == 0 or (max_c / min_c) > max_imbalance_ratio:
                errors.append(
                    f"Class imbalance in {split_name}: min={min_c}, max={max_c}, "
                    f"ratio={max_c / max(min_c, 1):.2f} > {max_imbalance_ratio}"
                )

    if len(all_classes) != expected_classes:
        errors.append(
            f"Expected {expected_classes} classes, found {len(all_classes)} across splits."
        )

    for sha, occurrences in sorted(seen_hashes_global.items()):
        if len(occurrences) > 1:
            splits_involved = {sp for sp, _ in occurrences}
            paths_involved = [f"{sp}:{p}" for sp, p in occurrences]
            if len(splits_involved) > 1:
                errors.append(
                    f"Duplicate image content leakage across splits ({sha[:12]}): "
                    f"{', '.join(paths_involved)}"
                )
            else:
                warnings.append(
                    f"Duplicate image content within split ({sha[:12]}): "
                    f"{', '.join(paths_involved)}"
                )

    reports_dir.mkdir(parents=True, exist_ok=True)
    report_path = reports_dir / "validation.json"
    report = {
        "dataset": "oxford-iiit-pets",
        "passed": len(errors) == 0,
        "split_counts": split_counts,
        "num_classes": len(all_classes),
        "errors": errors,
        "warnings": warnings,
        "report_path": str(report_path),
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")

    if errors:
        raise DataValidationError(
            f"Dataset validation failed with {len(errors)} error(s): {errors[0]}",
            details={"error_count": len(errors), "errors": errors, "report_path": str(report_path)},
        )

    return report
