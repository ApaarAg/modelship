# ModelShip Experimentation Framework (Milestone 4)

## 1. Supported Architectures

| Architecture (`--arch`) | Description | Key Configurable Options |
| --- | --- | --- |
| `resnet18` | ImageNet-pretrained ResNet18 baseline (37-class `fc` head) | `--pretrained/--no-pretrained` |
| `custom_cnn` | Convolutional blocks built from scratch (`Conv2d -> Norm -> Act -> Pool`) | `--base-channels`, `--num-blocks`, `--norm`, `--activation`, `--pool`, `--dropout` |
| `deeper_cnn` | Multi-stage CNN with configurable blocks per stage | `--base-channels`, `--blocks-per-stage`, `--norm`, `--activation`, `--pool`, `--dropout` |
| `bn_dropout_cnn` | Regularized multi-stage CNN with BatchNorm/GroupNorm + 2D/1D Dropout | `--base-channels`, `--blocks-per-stage`, `--norm` (`batchnorm`/`groupnorm`), `--dropout` |
| `residual_cnn` | Custom residual CNN using `ResidualBlock` skip connections | `--base-channels`, `--blocks-per-stage`, `--norm`, `--activation`, `--dropout` |

Inspect any architecture's parameter budget offline before launching training:

```powershell
mship model summary --arch residual_cnn --base-channels 32 --blocks-per-stage 2
```

---

## 2. Experiment Configuration & Validation

`ExperimentConfig` (alias of `TrainingConfig`) validates architecture, optimization, augmentation, and runtime parameters before execution:
- **Optimizers:** `adamw`, `adam`, `sgd` (with `--momentum`)
- **Schedulers:** `cosine`, `step`, `reduce_on_plateau`, `none`
- **Normalization:** `batchnorm`, `groupnorm`, `none`
- **Activations:** `relu`, `gelu`, `silu`
- **Augmentations:** `none`, `standard`, `strong`
- **Validation guards:** Rejects `pretrained=True` on custom architectures, `norm="none"` on `bn_dropout_cnn`, invalid dropout/channel ranges, and out-of-range hyperparameters.

---

## 3. Evaluation & Split Discipline

- **Validation split (`val.json`, 551 images):** Used for checkpoint selection, early stopping, classification metrics (accuracy, per-class/macro/weighted precision/recall/F1, confusion matrix, `classification_report_val.txt`), and train/val gap analysis.
- **Gate split (`gate.json`, 736 images):** Reserved strictly for release gate evaluation in later milestones; never used for tuning.
- **Official test split (`test.json`, 3,669 images):** Remains locked and inaccessible to training and experimentation.

---

## 4. CLI Commands (Windows PowerShell)

```powershell
.\.venv\Scripts\Activate.ps1

# Inspect model parameter count and size
mship model summary --arch custom_cnn --base-channels 32 --num-blocks 4

# Run an experiment
mship experiment run --arch residual_cnn --epochs 10 --batch-size 32 --optimizer adamw --scheduler cosine --lr 0.0003 --seed 42 --device auto

# List, inspect, and compare runs
mship experiment list
mship experiment show <run-id>
mship experiment compare <run-id-1> <run-id-2>
```

---

## 5. Initial 4-Phase Experiment Plan

Change one major variable at a time, track every run in MLflow + `.modelship/artifacts/runs/`, and compare validation accuracy, macro F1, and train/val generalization gap rather than training accuracy:

### Phase A — Baselines
1. `resnet18` (`pretrained=True`, `adamw`, `cosine`, `lr=3e-4`, `batch_size=32`, `epochs=10`)
2. `custom_cnn` (`base_channels=32`, `num_blocks=3`, `norm=none`, `dropout=0.0`)
3. `deeper_cnn` (`base_channels=32`, `blocks_per_stage=2`, `norm=batchnorm`)

### Phase B — Architecture Experiments
1. Residual connections: `residual_cnn` vs `deeper_cnn` at matched channel width.
2. Normalization: `custom_cnn` with `norm=batchnorm` vs `norm=groupnorm` vs `norm=none`.
3. Dropout variations: `bn_dropout_cnn` with `dropout=0.1`, `0.3`, `0.5`.
4. Channel capacity: `base_channels=16`, `32`, `64` (keep batch size within RTX 4060 8 GB VRAM).

### Phase C — Optimization Experiments
1. Optimizer: `adamw` vs `adam` vs `sgd` (e.g. `lr=1e-2, momentum=0.9`).
2. Learning rate sweep: `1e-4`, `3e-4`, `1e-3` on best custom architecture.
3. Scheduler: `cosine` vs `step` vs `reduce_on_plateau`.
4. Weight decay & batch size: `weight_decay` (`0.0`, `1e-4`, `1e-3`) and `batch_size` (`16`, `32`, `64`).

### Phase D — Generalization & Error Analysis
1. Augmentation sweep: `none` vs `standard` vs `strong`.
2. Train/val gap inspection (`eval_val.json` -> `curves.train_val_accuracy_gap`).
3. Per-class precision/recall/F1 and confusion matrix inspection (`classification_report_val.txt`) to diagnose confused breeds.
