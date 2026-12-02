"""Model training orchestration for ModelShip."""

from modelship.train.checkpoint import (
    build_model_metadata,
    load_checkpoint_safetensors,
    save_checkpoint_safetensors,
)
from modelship.train.config import TrainingConfig
from modelship.train.dataset import PetsManifestDataset, build_class_to_idx, load_split_samples
from modelship.train.model import build_resnet18_classifier, resolve_device
from modelship.train.reproducibility import make_generator, seed_worker, set_seed
from modelship.train.trainer import train_pets_model

__all__ = [
    "PetsManifestDataset",
    "TrainingConfig",
    "build_class_to_idx",
    "build_model_metadata",
    "build_resnet18_classifier",
    "load_checkpoint_safetensors",
    "load_split_samples",
    "make_generator",
    "resolve_device",
    "save_checkpoint_safetensors",
    "seed_worker",
    "set_seed",
    "train_pets_model",
]
