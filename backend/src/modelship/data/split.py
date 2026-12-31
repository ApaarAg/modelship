"""Deterministic, stratified dataset splitting for Oxford-IIIT Pets.

Note on identity independence:
    Oxford-IIIT Pets does not provide individual animal, owner, or photographer
    identifiers. Patient/identity-independent splitting is therefore not
    applicable to this dataset. Splitting is stratified by breed class (37 classes)
    with a deterministic seed, and the official ``test.txt`` partition is kept
    locked solely for final evaluation.
"""

import json
import random
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from modelship.contracts.canonical_json import canonical_dumps
from modelship.data.inspect import AnnotationRecord, parse_annotation_file
from modelship.exceptions import DataPipelineError
from modelship.hashing import hash_file

DEFAULT_SPLIT_SEED = 42
TRAIN_RATIO = 0.65
VAL_RATIO = 0.15
GATE_RATIO = 0.20


def _allocate_counts(total: int) -> tuple[int, int, int]:
    """Allocate ``total`` items into (train, val, gate) for 65% / 15% / 20%."""
    if total < 3:
        raise DataPipelineError(
            f"Class has only {total} samples; need at least 3 for train/val/gate splitting.",
            details={"class_total": total},
        )

    n_val = max(1, round(total * VAL_RATIO))
    n_gate = max(1, round(total * GATE_RATIO))
    n_train = total - n_val - n_gate

    while n_train < 1:
        if n_gate >= n_val and n_gate > 1:
            n_gate -= 1
        elif n_val > 1:
            n_val -= 1
        n_train = total - n_val - n_gate

    return n_train, n_val, n_gate


def _build_split_entries(
    records: list[AnnotationRecord],
    images_dir: Path,
) -> list[dict[str, Any]]:
    """Build deterministic manifest entries with relative POSIX paths and SHA-256."""
    entries: list[dict[str, Any]] = []
    for record in sorted(records, key=lambda r: r.image_id):
        filename = f"{record.image_id}.jpg"
        img_path = images_dir / filename
        if not img_path.is_file():
            raise DataPipelineError(
                f"Cannot create split manifest: missing image file {img_path}",
                details={"image_id": record.image_id, "path": str(img_path)},
            )
        entries.append(
            {
                "image_id": record.image_id,
                "relative_path": f"images/{filename}",
                "class_id": record.class_id,
                "class_name": record.class_name,
                "species": record.species,
                "breed_id": record.breed_id,
                "size_bytes": img_path.stat().st_size,
                "sha256": hash_file(img_path),
            }
        )
    return entries


def split_pets_dataset(
    data_dir: Path | str,
    *,
    seed: int = DEFAULT_SPLIT_SEED,
) -> dict[str, Any]:
    """Deterministically split ``trainval.txt`` into 65/15/20 and lock ``test.txt``.

    Returns:
        Summary dictionary with split counts, class distributions, and manifest paths.
    """
    pets_root = Path(data_dir) / "pets"
    extracted_dir = pets_root / "extracted"
    images_dir = extracted_dir / "images"
    annotations_dir = extracted_dir / "annotations"
    splits_dir = pets_root / "splits"

    trainval_records, invalid_tv = parse_annotation_file(annotations_dir / "trainval.txt")
    test_records, invalid_test = parse_annotation_file(annotations_dir / "test.txt")

    if invalid_tv or invalid_test:
        raise DataPipelineError(
            "Invalid rows found in trainval.txt or test.txt.",
            details={
                "invalid_trainval": len(invalid_tv),
                "invalid_test": len(invalid_test),
            },
        )

    by_class: dict[str, list[AnnotationRecord]] = defaultdict(list)
    for rec in trainval_records:
        by_class[rec.class_name].append(rec)

    rng = random.Random(seed)
    train_records: list[AnnotationRecord] = []
    val_records: list[AnnotationRecord] = []
    gate_records: list[AnnotationRecord] = []

    for class_name in sorted(by_class):
        class_items = sorted(by_class[class_name], key=lambda r: r.image_id)
        rng.shuffle(class_items)
        n_train, n_val, _n_gate = _allocate_counts(len(class_items))
        train_records.extend(class_items[:n_train])
        val_records.extend(class_items[n_train : n_train + n_val])
        gate_records.extend(class_items[n_train + n_val :])

    # Verify zero overlap across all 4 partitions
    seen_ids: dict[str, str] = {}
    for split_name, group in (
        ("train", train_records),
        ("val", val_records),
        ("gate", gate_records),
        ("test", test_records),
    ):
        for rec in group:
            if rec.image_id in seen_ids:
                raise DataPipelineError(
                    f"Split overlap detected for image {rec.image_id!r} "
                    f"between {seen_ids[rec.image_id]} and {split_name}.",
                    details={"image_id": rec.image_id},
                )
            seen_ids[rec.image_id] = split_name

    splits_dir.mkdir(parents=True, exist_ok=True)
    split_payloads = {
        "train": _build_split_entries(train_records, images_dir),
        "val": _build_split_entries(val_records, images_dir),
        "gate": _build_split_entries(gate_records, images_dir),
        "test": _build_split_entries(test_records, images_dir),
    }

    manifest_paths: dict[str, str] = {}
    class_distributions: dict[str, dict[str, int]] = {}
    for split_name, entries in split_payloads.items():
        manifest_obj = {
            "schema_version": "1.0.0",
            "dataset": "oxford-iiit-pets",
            "split": split_name,
            "seed": seed,
            "locked": split_name == "test",
            "count": len(entries),
            "samples": entries,
        }
        out_path = splits_dir / f"{split_name}.json"
        out_path.write_text(canonical_dumps(manifest_obj), encoding="utf-8")
        manifest_paths[split_name] = str(out_path)
        class_distributions[split_name] = dict(
            sorted(Counter(entry["class_name"] for entry in entries).items())
        )

    summary = {
        "dataset": "oxford-iiit-pets",
        "seed": seed,
        "ratios": {"train": TRAIN_RATIO, "val": VAL_RATIO, "gate": GATE_RATIO},
        "counts": {name: len(entries) for name, entries in split_payloads.items()},
        "manifest_paths": manifest_paths,
        "class_distributions": class_distributions,
        "identity_limitation": (
            "Patient/identity-independent splitting is not applicable: "
            "Oxford-IIIT Pets has no animal or photographer IDs."
        ),
    }
    (splits_dir / "splits_summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return summary
