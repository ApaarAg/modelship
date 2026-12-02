"""Modular PyTorch training loop for Oxford-IIIT Pets ResNet18."""

import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import torch
import torch.nn as nn
from torch.utils.data import DataLoader

from modelship.config import load_config
from modelship.exceptions import TrainingError
from modelship.logging import get_logger
from modelship.preprocess.transforms import build_eval_transforms, build_train_transforms
from modelship.train.checkpoint import save_checkpoint_safetensors, save_run_artifacts
from modelship.train.config import TrainingConfig
from modelship.train.dataset import PetsManifestDataset, load_split_samples
from modelship.train.model import build_resnet18_classifier, resolve_device
from modelship.train.reproducibility import make_generator, seed_worker, set_seed
from modelship.train.tracking import MLflowTracker

logger = get_logger("train.trainer")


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


def _default_run_dir(seed: int) -> Path:
    stamp = datetime.now(tz=UTC).strftime("%Y%m%d-%H%M%S")
    return load_config().artifacts_dir / "runs" / f"run-{stamp}-seed{seed}"


def train_pets_model(config: TrainingConfig) -> dict[str, Any]:
    """Execute the full reproducible ResNet18 training pipeline on Oxford-IIIT Pets."""
    set_seed(config.seed)
    device = resolve_device(config.device)
    run_dir = Path(config.run_dir) if config.run_dir is not None else _default_run_dir(config.seed)

    train_ds = PetsManifestDataset(
        data_dir=config.data_dir,
        split="train",
        transform=build_train_transforms(),
    )
    val_ds = PetsManifestDataset(
        data_dir=config.data_dir,
        split="val",
        transform=build_eval_transforms(),
        class_to_idx=train_ds.class_to_idx,
    )
    _, gate_manifest_sha256 = load_split_samples(
        Path(config.data_dir) / "pets" / "splits" / "gate.json"
    )

    if len(train_ds.class_to_idx) != config.num_classes:
        raise TrainingError(
            f"Dataset has {len(train_ds.class_to_idx)} classes, "
            f"but config.num_classes={config.num_classes}.",
            details={
                "dataset_classes": len(train_ds.class_to_idx),
                "config_num_classes": config.num_classes,
            },
        )

    split_manifest_digests = {
        "train": train_ds.manifest_sha256,
        "val": val_ds.manifest_sha256,
        "gate": gate_manifest_sha256,
    }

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

    model = build_resnet18_classifier(
        num_classes=config.num_classes,
        pretrained=config.pretrained,
    ).to(device)
    criterion = nn.CrossEntropyLoss()
    optimizer = torch.optim.AdamW(
        model.parameters(),
        lr=config.learning_rate,
        weight_decay=config.weight_decay,
    )
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=config.epochs)

    amp_enabled = config.use_amp and device.type == "cuda"
    scaler = torch.amp.GradScaler("cuda", enabled=amp_enabled) if amp_enabled else None

    tracker = MLflowTracker(config)
    tracker.start(split_manifest_digests=split_manifest_digests)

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
            model=model,
            loader=train_loader,
            criterion=criterion,
            device=device,
            optimizer=optimizer,
            scaler=scaler,
            amp_enabled=amp_enabled,
        )
        val_loss, val_acc = _run_epoch(
            model=model,
            loader=val_loader,
            criterion=criterion,
            device=device,
            amp_enabled=amp_enabled,
        )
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
                model,
                best_checkpoint_path,
                metadata={"epoch": str(epoch), "seed": str(config.seed)},
            )
        else:
            epochs_without_improvement += 1

        logger.info(
            "Epoch completed",
            extra={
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
        model,
        final_checkpoint_path,
        metadata={"epoch": str(len(history)), "seed": str(config.seed)},
    )

    mlflow_status = tracker.finish(
        summary_metrics={
            "best_epoch": float(best_epoch),
            "best_val_accuracy": best_val_acc,
            "best_val_loss": best_val_loss,
            "total_duration_seconds": total_duration,
        },
        best_checkpoint_path=best_checkpoint_path,
    )

    summary = save_run_artifacts(
        run_dir=run_dir,
        config=config,
        class_to_idx=train_ds.class_to_idx,
        history=history,
        best_checkpoint_path=best_checkpoint_path,
        best_checkpoint_sha256=best_sha256,
        final_checkpoint_path=final_checkpoint_path,
        final_checkpoint_sha256=final_sha256,
        split_manifest_digests=split_manifest_digests,
        best_epoch=best_epoch,
        best_val_accuracy=best_val_acc,
        best_val_loss=best_val_loss,
        total_duration_seconds=total_duration,
        device_used=str(device),
        mlflow_status=mlflow_status,
    )
    return summary
