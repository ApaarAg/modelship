"""Model training, custom architectures, evaluation, and experimentation for ModelShip."""

from modelship.train.architectures import (
    SUPPORTED_ARCHITECTURES,
    ArchitectureName,
    BNDropoutCNN,
    CustomCNN,
    DeeperCNN,
    ResidualCNN,
    build_architecture,
    summarize_model,
)
from modelship.train.blocks import ConvBlock, ResidualBlock, init_weights
from modelship.train.checkpoint import (
    build_model_metadata,
    load_checkpoint_safetensors,
    save_checkpoint_safetensors,
)
from modelship.train.config import ExperimentConfig, TrainingConfig, load_config_overrides
from modelship.train.dataset import PetsManifestDataset, build_class_to_idx, load_split_samples
from modelship.train.evaluate import (
    compute_classification_metrics,
    compute_curve_analysis,
    evaluate_model_loader,
    evaluate_saved_run,
)
from modelship.train.experiments import (
    compare_experiment_runs,
    list_experiment_runs,
    load_experiment_run,
)
from modelship.train.model import build_resnet18_classifier, resolve_device
from modelship.train.reproducibility import make_generator, seed_worker, set_seed
from modelship.train.trainer import train_model, train_pets_model

__all__ = [
    "SUPPORTED_ARCHITECTURES",
    "ArchitectureName",
    "BNDropoutCNN",
    "ConvBlock",
    "CustomCNN",
    "DeeperCNN",
    "ExperimentConfig",
    "PetsManifestDataset",
    "ResidualBlock",
    "ResidualCNN",
    "TrainingConfig",
    "build_architecture",
    "build_class_to_idx",
    "build_model_metadata",
    "build_resnet18_classifier",
    "compare_experiment_runs",
    "compute_classification_metrics",
    "compute_curve_analysis",
    "evaluate_model_loader",
    "evaluate_saved_run",
    "init_weights",
    "list_experiment_runs",
    "load_checkpoint_safetensors",
    "load_config_overrides",
    "load_experiment_run",
    "load_split_samples",
    "make_generator",
    "resolve_device",
    "save_checkpoint_safetensors",
    "seed_worker",
    "set_seed",
    "summarize_model",
    "train_model",
    "train_pets_model",
]
