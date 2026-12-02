"""Local status reporting for the ModelShip Pets data pipeline."""

import json
from pathlib import Path
from typing import Any


def get_pets_status(data_dir: Path | str, project_root: Path | str = ".") -> dict[str, Any]:
    """Return a summary of local raw archives, extracted data, reports, splits, and DVC."""
    pets_root = Path(data_dir) / "pets"
    raw_dir = pets_root / "raw"
    extracted_dir = pets_root / "extracted"
    reports_dir = pets_root / "reports"
    splits_dir = pets_root / "splits"
    root = Path(project_root)

    raw_archives = (
        sorted(p.name for p in raw_dir.iterdir() if p.is_file()) if raw_dir.is_dir() else []
    )
    extracted_ready = (extracted_dir / "images").is_dir() and (
        extracted_dir / "annotations" / "list.txt"
    ).is_file()

    inspection_path = reports_dir / "inspection.json"
    validation_path = reports_dir / "validation.json"
    splits_summary_path = splits_dir / "splits_summary.json"

    inspection_summary: dict[str, Any] | None = None
    if inspection_path.is_file():
        raw_insp = json.loads(inspection_path.read_text(encoding="utf-8"))
        inspection_summary = {
            "total_valid_images": raw_insp.get("total_valid_images"),
            "num_classes": raw_insp.get("num_classes"),
            "corrupted_count": len(raw_insp.get("corrupted_images", [])),
            "missing_count": len(raw_insp.get("missing_images", [])),
        }

    validation_summary: dict[str, Any] | None = None
    if validation_path.is_file():
        raw_val = json.loads(validation_path.read_text(encoding="utf-8"))
        validation_summary = {
            "passed": raw_val.get("passed"),
            "error_count": len(raw_val.get("errors", [])),
            "warning_count": len(raw_val.get("warnings", [])),
        }

    split_counts: dict[str, int] | None = None
    if splits_summary_path.is_file():
        split_counts = json.loads(splits_summary_path.read_text(encoding="utf-8")).get("counts")

    return {
        "dataset": "oxford-iiit-pets",
        "pets_root": str(pets_root),
        "raw_archives": raw_archives,
        "extracted_ready": extracted_ready,
        "inspection": inspection_summary,
        "splits": split_counts,
        "validation": validation_summary,
        "dvc_initialized": (root / ".dvc").is_dir(),
        "dvc_pipeline_present": (root / "dvc.yaml").is_file(),
    }
