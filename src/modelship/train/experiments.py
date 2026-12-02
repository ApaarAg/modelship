"""Experiment listing, inspection, and multi-run comparison utilities."""

import json
from pathlib import Path
from typing import Any

from modelship.config import load_config
from modelship.exceptions import TrainingError


def resolve_runs_root(runs_dir: Path | str | None = None) -> Path:
    """Resolve the root directory containing experiment run folders."""
    if runs_dir is not None:
        return Path(runs_dir)
    return load_config().artifacts_dir / "runs"


def resolve_run_dir(run_ref: Path | str, *, runs_dir: Path | str | None = None) -> Path:
    """Resolve a run reference (either a directory path or a run ID)."""
    candidate = Path(run_ref)
    if candidate.is_dir():
        return candidate
    by_id = resolve_runs_root(runs_dir) / str(run_ref)
    if by_id.is_dir():
        return by_id
    raise TrainingError(
        f"Training run not found: {run_ref}",
        details={"run_ref": str(run_ref)},
    )


def load_experiment_run(
    run_ref: Path | str,
    *,
    runs_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Load ``run_summary.json`` for a given run ID or path."""
    run_path = resolve_run_dir(run_ref, runs_dir=runs_dir)
    summary_path = run_path / "run_summary.json"
    if not summary_path.is_file():
        raise TrainingError(
            f"run_summary.json not found in {run_path}",
            details={"path": str(summary_path)},
        )
    try:
        data = json.loads(summary_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TrainingError(
            f"Failed to parse {summary_path}: {exc}",
            details={"path": str(summary_path)},
        ) from exc

    if not isinstance(data, dict):
        raise TrainingError(f"Malformed run_summary.json in {run_path}")
    return data


def list_experiment_runs(
    *,
    runs_dir: Path | str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """List all valid experiment summaries and any corrupt run directories."""
    root = resolve_runs_root(runs_dir)
    if not root.is_dir():
        return [], []

    valid_runs: list[dict[str, Any]] = []
    corrupt_runs: list[dict[str, str]] = []
    for summary_path in sorted(root.glob("*/run_summary.json")):
        try:
            data = json.loads(summary_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Expected JSON object")
            valid_runs.append(data)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            corrupt_runs.append({"run_id": summary_path.parent.name, "error": str(exc)})

    return valid_runs, corrupt_runs


def compare_experiment_runs(
    run_refs: list[str] | list[Path] | None = None,
    *,
    runs_dir: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Compare multiple runs side-by-side, sorted by best validation accuracy descending."""
    if run_refs:
        summaries = [load_experiment_run(ref, runs_dir=runs_dir) for ref in run_refs]
    else:
        summaries, _ = list_experiment_runs(runs_dir=runs_dir)
        if not summaries:
            raise TrainingError("No valid experiment runs found to compare.")

    rows: list[dict[str, Any]] = []
    for summary in summaries:
        hparams = summary.get("hyperparameters", {})
        model_info = summary.get("model_summary") or {}
        eval_val = summary.get("eval_val") or {}

        rows.append(
            {
                "run_id": summary.get("run_id"),
                "architecture": summary.get("architecture", "resnet18"),
                "total_params": model_info.get("total_params"),
                "approx_size_mb": model_info.get("approx_size_mb"),
                "optimizer": hparams.get("optimizer", "adamw"),
                "scheduler": hparams.get("scheduler", "cosine"),
                "learning_rate": hparams.get("learning_rate"),
                "augmentation": hparams.get("augmentation", "standard"),
                "best_epoch": summary.get("best_epoch"),
                "best_val_accuracy": float(summary.get("best_val_accuracy", 0.0)),
                "best_val_loss": float(summary.get("best_val_loss", 0.0)),
                "macro_f1": eval_val.get("macro_f1"),
                "train_val_accuracy_gap": eval_val.get("train_val_accuracy_gap"),
                "total_duration_seconds": float(summary.get("total_duration_seconds", 0.0)),
            }
        )

    rows.sort(
        key=lambda row: (-row["best_val_accuracy"], row["best_val_loss"]),
    )
    return rows
