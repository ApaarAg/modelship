# ModelShip Training Pipeline Guide (Milestone 3)

## 1. Architecture & Data Flow

ModelShip's training pipeline connects the verified Oxford-IIIT Pets split manifests to PyTorch + torchvision training and Safetensors checkpointing:

```text
.modelship/data/pets/splits/{train,val,gate}.json
        │   (test.json is locked & never loaded during training/tuning)
        ▼
PetsManifestDataset (lazy RGB + EXIF orientation + path/corrupt validation)
        │
        ├── train: RandomResizedCrop(224) + RandomHorizontalFlip + ColorJitter + ImageNet Normalize
        └── val:   Resize(256) + CenterCrop(224) + ImageNet Normalize
        ▼
ResNet18 (IMAGENET1K_V1 pretrained, 37-class linear head)
        │   CrossEntropyLoss + AdamW + CosineAnnealingLR + optional CUDA AMP
        ▼
Run Directory (.modelship/artifacts/runs/run-<timestamp>-seed<seed>/)
        ├── checkpoints/best.safetensors & final.safetensors
        ├── model_metadata.json, preprocess_spec.json & best_checkpoint_artifact.json
        ├── training_config.json, class_to_idx.json, history.json, run_summary.json
        └── MLflow 3 SQLite tracking (sqlite:///.modelship/mlflow.db)
```

> **Locked Test Split Policy:** `test.json` (`3,669` images) has `"locked": true` and is explicitly rejected by `PetsManifestDataset` and `load_split_samples`. It must never be used for training, early stopping, or hyperparameter tuning.

---

## 2. Configuration Options (`TrainingConfig`)

| Parameter | CLI Flag | Default | Description |
| --- | --- | --- | --- |
| `epochs` | `--epochs` | `10` | Maximum training epochs |
| `batch_size` | `--batch-size` | `32` | Mini-batch size |
| `learning_rate` | `--lr` | `0.0003` | AdamW learning rate |
| `weight_decay` | `--weight-decay` | `0.0001` | AdamW weight decay |
| `seed` | `--seed` | `42` | Random seed (Python, NumPy, PyTorch, DataLoader) |
| `device` | `--device` | `auto` | `auto` (CUDA if available else CPU), `cpu`, or `cuda` |
| `num_workers` | `--workers` | `0` | DataLoader workers (`0` is safest on Windows) |
| `early_stopping_patience` | `--patience` | `3` | Stop after N epochs without val accuracy/loss improvement |
| `use_amp` | `--no-amp` | `True` | Mixed precision on CUDA hardware |
| `pretrained` | `--no-pretrained` | `True` | Load `ResNet18_Weights.IMAGENET1K_V1` |
| `enable_mlflow` | `--no-mlflow` | `True` | Log params, metrics, and best checkpoint to MLflow |

You can also pass a JSON or YAML file via `--config path/to/train.yaml`; explicit CLI flags override file values.

---

## 3. CLI Usage Examples (Windows PowerShell)

```powershell
.\.venv\Scripts\Activate.ps1

# Train with defaults (ResNet18, 10 epochs, seed=42, SQLite MLflow)
mship train run

# Train with custom hyperparameters
mship train run --epochs 5 --batch-size 16 --lr 0.0003 --seed 42 --device auto --workers 0

# Train from a YAML config file
mship train run --config .\train.yaml

# Inspect recorded training runs
mship train list
mship train show .\.modelship\artifacts\runs\<run-id>
```

---

## 4. Checkpoint Format & Contracts

- **Weights:** Saved in **Safetensors** (`best.safetensors`, `final.safetensors`) with tensor-only payloads.
- **Integrity:** Every checkpoint's SHA-256 is computed using `modelship.hashing.hash_file` and recorded in `run_summary.json` and `best_checkpoint_artifact.json` (`ArtifactMetadata`).
- **Contract metadata:** `model_metadata.json` stores a canonical-JSON `ModelMetadata` contract (`name="oxford-pets-resnet18"`, `framework="pytorch"`, `shape=[-1, 3, 224, 224]` → `[-1, 37]`).

---

## 5. MLflow 3 Tracking Behavior

- Uses MLflow 3 for **experiment tracking only** (MLflow Model Registry is out of scope; ModelShip owns the model lifecycle).
- Defaults to a local SQLite backend: `sqlite:///<work_dir>/mlflow.db` (configurable via `MODELSHIP_MLFLOW_TRACKING_URI` and `MODELSHIP_MLFLOW_EXPERIMENT_NAME`).
- Logs hyperparameters, split manifest SHA-256 digests (`train`, `val`, `gate`), per-epoch `train_loss`, `train_accuracy`, `val_loss`, `val_accuracy`, `learning_rate`, `epoch_duration_seconds`, total duration, and `best.safetensors` as an artifact.
- **Graceful fallback:** If MLflow is unavailable or fails, `MLflowTracker` logs an explicit warning and training completes normally without failing.

---

## 6. Reproducibility Limitations

- Setting `seed` configures Python `random`, NumPy, PyTorch CPU/CUDA RNGs, `cudnn.deterministic = True`, `cudnn.benchmark = False`, and DataLoader `worker_init_fn` + `Generator`.
- Exact bit-for-bit reproducibility is not guaranteed across different hardware (CPU vs CUDA), different PyTorch/CUDA versions, or when non-deterministic CUDA kernels are used.

---

## 7. Running Tests

All unit and CLI tests use small synthetic images, `pretrained=False`, and mocked MLflow (no dataset or ImageNet downloads):

```powershell
pytest -v
ruff check .
ruff format --check .
```
