"""Modular PyTorch training and experimentation loop for Oxford-IIIT Pets."""

import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import torch
import torch.nn as nn
from torch.utils.data import DataLoader, Dataset

from modelship.config import load_config
from modelship.exceptions import TrainingError
from modelship.logging import get_logger
from modelship.preprocess.transforms import build_eval_transforms, build_train_transforms
from modelship.train.architectures import build_architecture, summarize_model
from modelship.train.checkpoint import (
    load_checkpoint_safetensors,
    save_checkpoint_safetensors,
    save_run_artifacts,
    write_preprocess_spec_file,
)
from modelship.train.config import TrainingConfig
from modelship.train.dataset import PetsManifestDataset, load_split_samples
from modelship.train.evaluate import compute_curve_analysis, evaluate_model_loader
from modelship.train.model import resolve_device
from modelship.train.reproducibility import make_generator, seed_worker, set_seed
from modelship.train.tracking import MLflowTracker

logger = get_logger("train.trainer")


def _build_optimizer(model: nn.Module, config: TrainingConfig) -> torch.optim.Optimizer:
    if config.optimizer == "adamw":
        return torch.optim.AdamW(
            model.parameters(),
            lr=config.learning_rate,
            weight_decay=config.weight_decay,
        )
    if config.optimizer == "adam":
        return torch.optim.Adam(
            model.parameters(),
            lr=config.learning_rate,
            weight_decay=config.weight_decay,
        )
    if config.optimizer == "sgd":
        return torch.optim.SGD(
            model.parameters(),
            lr=config.learning_rate,
            momentum=config.momentum,
            weight_decay=config.weight_decay,
        )
    raise TrainingError(f"Unsupported optimizer: {config.optimizer!r}")


def _build_scheduler(
    optimizer: torch.optim.Optimizer,
    config: TrainingConfig,
) -> torch.optim.lr_scheduler.LRScheduler | torch.optim.lr_scheduler.ReduceLROnPlateau | None:
    if config.scheduler == "cosine":
        return torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=config.epochs)
    if config.scheduler == "step":
        return torch.optim.lr_scheduler.StepLR(
            optimizer,
            step_size=config.scheduler_step_size,
            gamma=config.scheduler_gamma,
        )
    if config.scheduler == "reduce_on_plateau":
        return torch.optim.lr_scheduler.ReduceLROnPlateau(
            optimizer,
            mode="min",
            factor=config.scheduler_gamma,
            patience=max(1, config.early_stopping_patience - 1),
        )
    if config.scheduler == "none":
        return None
    raise TrainingError(f"Unsupported scheduler: {config.scheduler!r}")


def _run_epoch(
    *,
    model: nn.Module,
    loader: DataLoader[tuple[torch.Tensor, int]],
    criterion: nn.Module,
    device: torch.device,
    optimizer: torch.optim.Optimizer | None = None,
    scaler: torch.amp.GradScaler | None = None,
    amp_enabled: bool = False,
) -> tuple[float, float]:
    """Run one training or evaluation epoch and return ``(avg_loss, accuracy)``."""
    is_train = optimizer is not None
    model.train(mode=is_train)

    total_loss = 0.0
    total_correct = 0
    total_samples = 0
    amp_device = "cuda" if device.type == "cuda" else "cpu"

    with torch.set_grad_enabled(is_train):
        for inputs, targets in loader:
            inputs = inputs.to(device, non_blocking=device.type == "cuda")
            targets = targets.to(device, non_blocking=device.type == "cuda")

            if is_train:
                optimizer.zero_grad(set_to_none=True)

            with torch.amp.autocast(amp_device, enabled=amp_enabled):
                logits = model(inputs)
                loss = criterion(logits, targets)

            if is_train and optimizer is not None:
                if scaler is not None and amp_enabled:
                    scaler.scale(loss).backward()
                    scaler.step(optimizer)
                    scaler.update()
                else:
                    loss.backward()
                    optimizer.step()

            batch_size = targets.size(0)
            total_loss += float(loss.item()) * batch_size
            preds = logits.argmax(dim=1)
            total_correct += int((preds == targets).sum().item())
            total_samples += batch_size

    if total_samples == 0:
        raise TrainingError("DataLoader yielded zero samples.")

    return total_loss / total_samples, total_correct / total_samples


def _default_run_dir(architecture: str, seed: int) -> Path:
    stamp = datetime.now(tz=UTC).strftime("%Y%m%d-%H%M%S")
    return load_config().artifacts_dir / "runs" / f"{architecture}-{stamp}-seed{seed}"


def train_model(
    config: TrainingConfig,
    *,
    model: nn.Module | None = None,
    train_dataset: Dataset[tuple[torch.Tensor, int]] | None = None,
    val_dataset: Dataset[tuple[torch.Tensor, int]] | None = None,
    class_to_idx: dict[str, int] | None = None,
    class_names: Sequence[str] | None = None,
    split_manifest_digests: dict[str, str] | None = None,
    architecture_label: str | None = None,
) -> dict[str, Any]:
    """Train any PyTorch ``nn.Module`` on custom or manifest-backed datasets.

    When ``model``, ``train_dataset``, or ``val_dataset`` are omitted, ModelShip
    constructs the configured architecture and loads the Oxford-IIIT Pets
    ``train``/``val`` manifests automatically (keeping ``test`` locked).
    """
    set_seed(config.seed)
    device = resolve_device(config.device)

    if (train_dataset is None) != (val_dataset is None):
        raise TrainingError(
            "Both train_dataset and val_dataset must be provided together when injecting datasets."
        )

    digests = dict(split_manifest_digests or {})
    if train_dataset is None or val_dataset is None:
        pets_train = PetsManifestDataset(
            data_dir=config.data_dir,
            split="train",
            transform=build_train_transforms(augmentation=config.augmentation),
        )
        pets_val = PetsManifestDataset(
            data_dir=config.data_dir,
            split="val",
            transform=build_eval_transforms(),
            class_to_idx=pets_train.class_to_idx,
        )
        _, gate_manifest_sha256 = load_split_samples(
            Path(config.data_dir) / "pets" / "splits" / "gate.json"
        )
        train_ds: Dataset[tuple[torch.Tensor, int]] = pets_train
        val_ds: Dataset[tuple[torch.Tensor, int]] = pets_val
        resolved_class_to_idx = dict(class_to_idx or pets_train.class_to_idx)
        digests.setdefault("train", pets_train.manifest_sha256)
        digests.setdefault("val", pets_val.manifest_sha256)
        digests.setdefault("gate", gate_manifest_sha256)
    else:
        train_ds = train_dataset
        val_ds = val_dataset
        if class_to_idx is not None:
            resolved_class_to_idx = dict(class_to_idx)
        elif class_names is not None:
            resolved_class_to_idx = {str(name): idx for idx, name in enumerate(class_names)}
        else:
            resolved_class_to_idx = {f"class_{i}": i for i in range(config.num_classes)}

    if len(resolved_class_to_idx) != config.num_classes:
        raise TrainingError(
            f"Dataset has {len(resolved_class_to_idx)} classes, "
            f"but config.num_classes={config.num_classes}.",
            details={
                "dataset_classes": len(resolved_class_to_idx),
                "config_num_classes": config.num_classes,
            },
        )

    if model is None:
        arch_label = architecture_label or config.architecture
        active_model = build_architecture(
            config.architecture,
            num_classes=config.num_classes,
            in_channels=config.in_channels,
            pretrained=config.resolved_pretrained,
            base_channels=config.base_channels,
            num_blocks=config.num_blocks,
            stage_channels=config.stage_channels,
            blocks_per_stage=config.blocks_per_stage,
            norm=config.norm,
            activation=config.activation,
            pool_type=config.pool_type,
            dropout=config.dropout,
        )
    else:
        arch_label = architecture_label or config.model_name or type(model).__name__
        active_model = model

    run_dir = (
        Path(config.run_dir)
        if config.run_dir is not None
        else _default_run_dir(arch_label, config.seed)
    )

    generator = make_generator(config.seed)
    pin_memory = device.type == "cuda"
    train_loader = DataLoader(
        train_ds,
        batch_size=config.batch_size,
        shuffle=True,
        num_workers=config.num_workers,
        worker_init_fn=seed_worker,
        generator=generator,
        pin_memory=pin_memory,
    )
    val_loader = DataLoader(
        val_ds,
        batch_size=config.batch_size,
        shuffle=False,
        num_workers=config.num_workers,
        worker_init_fn=seed_worker,
        pin_memory=pin_memory,
    )

    model_summary = summarize_model(
        active_model,
        architecture=arch_label,
        input_shape=(1, config.in_channels, config.input_height, config.input_width),
    )
    active_model = active_model.to(device)

    criterion = nn.CrossEntropyLoss()
    optimizer = _build_optimizer(active_model, config)
    scheduler = _build_scheduler(optimizer, config)

    amp_enabled = config.use_amp and device.type == "cuda"
    scaler = torch.amp.GradScaler("cuda", enabled=amp_enabled) if amp_enabled else None

    preprocess_spec_path, preprocess_spec_sha256 = write_preprocess_spec_file(run_dir, config)

    tracker = MLflowTracker(config)
    tracker.start(
        split_manifest_digests=digests,
        model_summary=model_summary,
        preprocess_spec_sha256=preprocess_spec_sha256,
    )

    best_checkpoint_path = run_dir / "checkpoints" / "best.safetensors"
    final_checkpoint_path = run_dir / "checkpoints" / "final.safetensors"

    best_val_acc = -1.0
    best_val_loss = float("inf")
    best_epoch = 0
    best_sha256 = ""
    epochs_without_improvement = 0
    history: list[dict[str, Any]] = []

    train_start = time.perf_counter()
    for epoch in range(1, config.epochs + 1):
        epoch_start = time.perf_counter()
        current_lr = float(optimizer.param_groups[0]["lr"])

        train_loss, train_acc = _run_epoch(
            model=active_model,
            loader=train_loader,
            criterion=criterion,
            device=device,
            optimizer=optimizer,
            scaler=scaler,
            amp_enabled=amp_enabled,
        )
        val_loss, val_acc = _run_epoch(
            model=active_model,
            loader=val_loader,
            criterion=criterion,
            device=device,
            amp_enabled=amp_enabled,
        )
        if scheduler is not None:
            if isinstance(scheduler, torch.optim.lr_scheduler.ReduceLROnPlateau):
                scheduler.step(val_loss)
            else:
                scheduler.step()
        epoch_duration = time.perf_counter() - epoch_start

        epoch_record = {
            "epoch": epoch,
            "train_loss": train_loss,
            "train_accuracy": train_acc,
            "val_loss": val_loss,
            "val_accuracy": val_acc,
            "learning_rate": current_lr,
            "epoch_duration_seconds": epoch_duration,
        }
        history.append(epoch_record)

        tracker.log_epoch(
            {
                "train_loss": train_loss,
                "train_accuracy": train_acc,
                "val_loss": val_loss,
                "val_accuracy": val_acc,
                "learning_rate": current_lr,
                "epoch_duration_seconds": epoch_duration,
            },
            step=epoch,
        )

        improved = (val_acc > best_val_acc) or (
            val_acc == best_val_acc and val_loss < best_val_loss
        )
        if improved:
            best_val_acc = val_acc
            best_val_loss = val_loss
            best_epoch = epoch
            epochs_without_improvement = 0
            _, best_sha256 = save_checkpoint_safetensors(
                active_model,
                best_checkpoint_path,
                metadata={"epoch": str(epoch), "seed": str(config.seed)},
            )
        else:
            epochs_without_improvement += 1

        logger.info(
            "Epoch completed",
            extra={
                "architecture": arch_label,
                "epoch": epoch,
                "train_loss": round(train_loss, 4),
                "val_acc": round(val_acc, 4),
                "duration_s": round(epoch_duration, 2),
            },
        )

        if epochs_without_improvement >= config.early_stopping_patience:
            logger.info("Early stopping triggered", extra={"epoch": epoch})
            break

    total_duration = time.perf_counter() - train_start
    _, final_sha256 = save_checkpoint_safetensors(
        active_model,
        final_checkpoint_path,
        metadata={"epoch": str(len(history)), "seed": str(config.seed)},
    )

    eval_report: dict[str, Any] | None = None
    summary_metrics: dict[str, float] = {
        "best_epoch": float(best_epoch),
        "best_val_accuracy": best_val_acc,
        "best_val_loss": best_val_loss,
        "total_duration_seconds": total_duration,
    }
    if config.run_validation_report and best_checkpoint_path.is_file():
        ordered_names = [
            name for name, _ in sorted(resolved_class_to_idx.items(), key=lambda kv: kv[1])
        ]
        load_checkpoint_safetensors(
            active_model,
            best_checkpoint_path,
            expected_sha256=best_sha256,
            device="cpu",
        )
        active_model = active_model.to(device)
        val_metrics = evaluate_model_loader(
            model=active_model,
            loader=val_loader,
            device=device,
            class_names=ordered_names,
        )
        curves = compute_curve_analysis(history)
        eval_report = {
            "split": "val",
            "architecture": arch_label,
            "checkpoint_sha256": best_sha256,
            "curves": curves,
            **val_metrics,
        }
        summary_metrics["val_macro_f1"] = float(val_metrics["macro_f1"])
        summary_metrics["val_weighted_f1"] = float(val_metrics["weighted_f1"])
        summary_metrics["train_val_accuracy_gap"] = float(curves["train_val_accuracy_gap"])

    mlflow_status = tracker.finish(
        summary_metrics=summary_metrics,
        best_checkpoint_path=best_checkpoint_path,
        extra_artifacts=(preprocess_spec_path,),
    )

    return save_run_artifacts(
        run_dir=run_dir,
        config=config,
        class_to_idx=resolved_class_to_idx,
        history=history,
        best_checkpoint_path=best_checkpoint_path,
        best_checkpoint_sha256=best_sha256,
        final_checkpoint_path=final_checkpoint_path,
        final_checkpoint_sha256=final_sha256,
        split_manifest_digests=digests,
        best_epoch=best_epoch,
        best_val_accuracy=best_val_acc,
        best_val_loss=best_val_loss,
        total_duration_seconds=total_duration,
        device_used=str(device),
        architecture_label=arch_label,
        model_summary=model_summary,
        preprocess_spec_path=preprocess_spec_path,
        preprocess_spec_sha256=preprocess_spec_sha256,
        eval_report=eval_report,
        mlflow_status=mlflow_status,
    )


def train_pets_model(config: TrainingConfig) -> dict[str, Any]:
    """Execute the reproducible Oxford-IIIT Pets training and evaluation pipeline."""
    return train_model(config)
