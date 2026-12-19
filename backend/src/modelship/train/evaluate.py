"""Evaluation metrics, confusion matrix, classification report, and curve analysis."""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import torch
import torch.nn as nn
from torch.utils.data import DataLoader, Dataset

from modelship.contracts import ArtifactMetadata
from modelship.exceptions import TrainingError
from modelship.preprocess.transforms import build_eval_transforms
from modelship.train.architectures import build_architecture
from modelship.train.checkpoint import load_checkpoint_safetensors
from modelship.train.config import TrainingConfig
from modelship.train.dataset import AllowedSplit, PetsManifestDataset
from modelship.train.model import DeviceOption, resolve_device


def compute_classification_metrics(
    y_true: Sequence[int],
    y_pred: Sequence[int],
    class_names: Sequence[str],
) -> dict[str, Any]:
    """Compute accuracy, precision/recall/F1 (per-class, macro, weighted), and confusion matrix."""
    if len(y_true) != len(y_pred):
        raise TrainingError(
            f"Prediction length ({len(y_pred)}) does not match target length ({len(y_true)})."
        )
    if not y_true:
        raise TrainingError("Cannot compute evaluation metrics on zero samples.")

    num_classes = len(class_names)
    if num_classes < 2:
        raise TrainingError(f"Expected >= 2 classes, got {num_classes}.")

    confusion = [[0 for _ in range(num_classes)] for _ in range(num_classes)]
    for t, p in zip(y_true, y_pred, strict=True):
        if not (0 <= t < num_classes) or not (0 <= p < num_classes):
            raise TrainingError(
                f"Label index out of range [0, {num_classes - 1}]: true={t}, pred={p}"
            )
        confusion[t][p] += 1

    total_samples = len(y_true)
    correct = sum(confusion[i][i] for i in range(num_classes))
    accuracy = correct / total_samples

    per_class: dict[str, dict[str, float | int]] = {}
    precision_list: list[float] = []
    recall_list: list[float] = []
    f1_list: list[float] = []
    supports: list[int] = []

    for idx, name in enumerate(class_names):
        tp = confusion[idx][idx]
        fp = sum(confusion[r][idx] for r in range(num_classes) if r != idx)
        fn = sum(confusion[idx][c] for c in range(num_classes) if c != idx)
        support = tp + fn

        precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        recall = tp / support if support > 0 else 0.0
        f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0

        per_class[name] = {
            "precision": round(precision, 6),
            "recall": round(recall, 6),
            "f1": round(f1, 6),
            "support": support,
        }
        precision_list.append(precision)
        recall_list.append(recall)
        f1_list.append(f1)
        supports.append(support)

    macro_precision = sum(precision_list) / num_classes
    macro_recall = sum(recall_list) / num_classes
    macro_f1 = sum(f1_list) / num_classes

    weighted_precision = sum(p * s for p, s in zip(precision_list, supports, strict=True)) / (
        total_samples
    )
    weighted_recall = sum(r * s for r, s in zip(recall_list, supports, strict=True)) / (
        total_samples
    )
    weighted_f1 = sum(f * s for f, s in zip(f1_list, supports, strict=True)) / total_samples

    report_text = format_classification_report(
        per_class=per_class,
        accuracy=accuracy,
        macro_avg=(macro_precision, macro_recall, macro_f1),
        weighted_avg=(weighted_precision, weighted_recall, weighted_f1),
        total_support=total_samples,
    )

    return {
        "total_samples": total_samples,
        "num_classes": num_classes,
        "accuracy": accuracy,
        "macro_precision": macro_precision,
        "macro_recall": macro_recall,
        "macro_f1": macro_f1,
        "weighted_precision": weighted_precision,
        "weighted_recall": weighted_recall,
        "weighted_f1": weighted_f1,
        "per_class": per_class,
        "confusion_matrix": confusion,
        "classification_report": report_text,
    }


def format_classification_report(
    *,
    per_class: dict[str, dict[str, float | int]],
    accuracy: float,
    macro_avg: tuple[float, float, float],
    weighted_avg: tuple[float, float, float],
    total_support: int,
) -> str:
    """Format a human-readable classification report table."""
    width = max([len(name) for name in per_class] + [12]) + 2
    header = f"{'Class':<{width}} {'Precision':>9} {'Recall':>9} {'F1':>9} {'Support':>9}"
    lines = [header, "-" * len(header)]

    for name, metrics in per_class.items():
        lines.append(
            f"{name:<{width}} "
            f"{float(metrics['precision']):>9.4f} "
            f"{float(metrics['recall']):>9.4f} "
            f"{float(metrics['f1']):>9.4f} "
            f"{int(metrics['support']):>9d}"
        )

    lines.append("-" * len(header))
    lines.append(f"{'accuracy':<{width}} {'':>9} {'':>9} {accuracy:>9.4f} {total_support:>9d}")
    lines.append(
        f"{'macro avg':<{width}} "
        f"{macro_avg[0]:>9.4f} {macro_avg[1]:>9.4f} {macro_avg[2]:>9.4f} {total_support:>9d}"
    )
    lines.append(
        f"{'weighted avg':<{width}} "
        f"{weighted_avg[0]:>9.4f} {weighted_avg[1]:>9.4f} {weighted_avg[2]:>9.4f} "
        f"{total_support:>9d}"
    )
    return "\n".join(lines)


def compute_curve_analysis(history: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Summarize train vs. validation curves and generalization gap from epoch history."""
    if not history:
        return {
            "epochs_completed": 0,
            "train_loss_curve": [],
            "val_loss_curve": [],
            "train_accuracy_curve": [],
            "val_accuracy_curve": [],
            "final_train_accuracy": 0.0,
            "final_val_accuracy": 0.0,
            "train_val_accuracy_gap": 0.0,
        }

    train_losses = [float(ep["train_loss"]) for ep in history]
    val_losses = [float(ep["val_loss"]) for ep in history]
    train_accs = [float(ep["train_accuracy"]) for ep in history]
    val_accs = [float(ep["val_accuracy"]) for ep in history]

    return {
        "epochs_completed": len(history),
        "train_loss_curve": train_losses,
        "val_loss_curve": val_losses,
        "train_accuracy_curve": train_accs,
        "val_accuracy_curve": val_accs,
        "final_train_accuracy": train_accs[-1],
        "final_val_accuracy": val_accs[-1],
        "train_val_accuracy_gap": train_accs[-1] - val_accs[-1],
    }


def evaluate_model_loader(
    *,
    model: nn.Module,
    loader: DataLoader[tuple[torch.Tensor, int]],
    device: torch.device,
    class_names: Sequence[str],
) -> dict[str, Any]:
    """Evaluate a PyTorch model over a DataLoader and return full classification metrics."""
    was_training = model.training
    model.eval()
    y_true: list[int] = []
    y_pred: list[int] = []

    with torch.no_grad():
        for inputs, targets in loader:
            inputs = inputs.to(device, non_blocking=device.type == "cuda")
            logits = model(inputs)
            preds = logits.argmax(dim=1).cpu().tolist()
            y_pred.extend(int(p) for p in preds)
            y_true.extend(int(t) for t in targets.tolist())

    model.train(was_training)
    return compute_classification_metrics(y_true, y_pred, class_names)


def evaluate_saved_run(
    run_dir: Path | str,
    *,
    split: AllowedSplit = "val",
    data_dir: Path | str | None = None,
    batch_size: int = 32,
    device: DeviceOption = "auto",
    num_workers: int = 0,
    model: nn.Module | None = None,
    dataset: Dataset[tuple[torch.Tensor, int]] | None = None,
) -> dict[str, Any]:
    """Load a completed training run's best checkpoint and evaluate on ``val`` or ``gate``."""
    root = Path(run_dir)
    config_path = root / "training_config.json"
    class_map_path = root / "class_to_idx.json"
    artifact_path = root / "best_checkpoint_artifact.json"
    history_path = root / "history.json"

    for required in (config_path, class_map_path, artifact_path):
        if not required.is_file():
            raise TrainingError(
                f"Required run artifact missing: {required}",
                details={"path": str(required)},
            )

    cfg = TrainingConfig.model_validate_json(config_path.read_text(encoding="utf-8"))
    class_to_idx: dict[str, int] = json.loads(class_map_path.read_text(encoding="utf-8"))
    class_names = [name for name, _ in sorted(class_to_idx.items(), key=lambda kv: kv[1])]
    best_artifact = ArtifactMetadata.from_json(artifact_path.read_bytes())

    resolved_data_dir = Path(data_dir) if data_dir is not None else cfg.data_dir
    active_dataset: Dataset[tuple[torch.Tensor, int]]
    if dataset is not None:
        active_dataset = dataset
    else:
        active_dataset = PetsManifestDataset(
            data_dir=resolved_data_dir,
            split=split,
            transform=build_eval_transforms(),
            class_to_idx=class_to_idx,
        )
    loader = DataLoader(
        active_dataset,
        batch_size=batch_size,
        shuffle=False,
        num_workers=num_workers,
    )

    torch_device = resolve_device(device)
    if model is None:
        active_model = build_architecture(
            cfg.architecture,
            num_classes=len(class_names),
            in_channels=cfg.in_channels,
            pretrained=False,
            base_channels=cfg.base_channels,
            num_blocks=cfg.num_blocks,
            stage_channels=cfg.stage_channels,
            blocks_per_stage=cfg.blocks_per_stage,
            norm=cfg.norm,
            activation=cfg.activation,
            pool_type=cfg.pool_type,
            dropout=cfg.dropout,
        )
        arch_label: str = cfg.architecture
    else:
        active_model = model
        arch_label = cfg.model_name or type(model).__name__

    ckpt_file = root / best_artifact.relative_path
    load_checkpoint_safetensors(
        active_model,
        ckpt_file,
        expected_sha256=best_artifact.sha256,
        device="cpu",
    )
    active_model = active_model.to(torch_device)

    metrics = evaluate_model_loader(
        model=active_model,
        loader=loader,
        device=torch_device,
        class_names=class_names,
    )

    history = json.loads(history_path.read_text(encoding="utf-8")) if history_path.is_file() else []
    curve_analysis = compute_curve_analysis(history)

    report = {
        "split": split,
        "architecture": arch_label,
        "checkpoint_sha256": best_artifact.sha256,
        "curves": curve_analysis,
        **metrics,
    }
    eval_json_path = root / f"eval_{split}.json"
    eval_txt_path = root / f"classification_report_{split}.txt"
    eval_json_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    eval_txt_path.write_text(metrics["classification_report"], encoding="utf-8")
    return report
