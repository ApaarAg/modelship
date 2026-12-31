"""Training and experiment configuration schema for ModelShip."""

import json
from pathlib import Path
from typing import Any, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from modelship.exceptions import TrainingError
from modelship.preprocess.transforms import AugmentationLevel
from modelship.train.architectures import ArchitectureName
from modelship.train.blocks import ActivationName, NormName, PoolName
from modelship.train.model import DeviceOption

OptimizerName = Literal["adamw", "adam", "sgd"]
SchedulerName = Literal["cosine", "step", "reduce_on_plateau", "none"]


def load_config_overrides(config_path: Path | str) -> dict[str, Any]:
    """Load JSON or YAML training/experiment configuration overrides."""
    path = Path(config_path)
    if not path.is_file():
        raise TrainingError(
            f"Training config file not found: {path}",
            details={"path": str(path)},
        )
    raw = path.read_text(encoding="utf-8")
    data = yaml.safe_load(raw) if path.suffix.lower() in (".yaml", ".yml") else json.loads(raw)

    if not isinstance(data, dict):
        raise TrainingError(
            f"Training config file must contain a mapping: {path}",
            details={"path": str(path)},
        )
    return data


class TrainingConfig(BaseModel):
    """Validated hyperparameters, architecture, and runtime settings for experiments."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    # Paths & run identity
    data_dir: Path = Path(".modelship") / "data"
    run_dir: Path | None = None
    experiment_name: str | None = None
    model_name: str | None = None

    # Model architecture
    architecture: ArchitectureName = "resnet18"
    pretrained: bool | None = None
    num_classes: int = Field(default=37, ge=2)
    in_channels: int = Field(default=3, ge=1)
    input_height: int = Field(default=224, ge=8)
    input_width: int = Field(default=224, ge=8)
    base_channels: int = Field(default=32, ge=8, le=256)
    num_blocks: int = Field(default=3, ge=1, le=6)
    stage_channels: list[int] | None = None
    blocks_per_stage: int = Field(default=2, ge=1, le=4)
    activation: ActivationName = "relu"
    norm: NormName = "batchnorm"
    pool_type: PoolName = "max"
    dropout: float = Field(default=0.2, ge=0.0, lt=1.0)

    # Optimization & training loop
    epochs: int = Field(default=10, ge=1)
    batch_size: int = Field(default=32, ge=1)
    optimizer: OptimizerName = "adamw"
    learning_rate: float = Field(default=3e-4, gt=0.0)
    weight_decay: float = Field(default=1e-4, ge=0.0)
    momentum: float = Field(default=0.9, ge=0.0, lt=1.0)
    scheduler: SchedulerName = "cosine"
    scheduler_step_size: int = Field(default=3, ge=1)
    scheduler_gamma: float = Field(default=0.1, gt=0.0, lt=1.0)
    augmentation: AugmentationLevel = "standard"
    early_stopping_patience: int = Field(default=3, ge=1)

    # Reproducibility, hardware, evaluation & tracking
    seed: int = Field(default=42, ge=0)
    device: DeviceOption = "auto"
    num_workers: int = Field(default=0, ge=0)
    use_amp: bool = True
    run_validation_report: bool = True
    enable_mlflow: bool = True
    mlflow_experiment_name: str | None = None
    mlflow_tracking_uri: str | None = None

    @property
    def resolved_pretrained(self) -> bool:
        """Return whether pretrained ImageNet weights should be loaded."""
        if self.pretrained is not None:
            return self.pretrained
        return self.architecture == "resnet18"

    @model_validator(mode="after")
    def _validate_combinations(self) -> Self:
        if self.architecture != "resnet18" and self.pretrained is True:
            raise ValueError(
                f"pretrained=True is only supported for 'resnet18', not {self.architecture!r}."
            )

        if self.architecture == "bn_dropout_cnn" and self.norm == "none":
            raise ValueError("bn_dropout_cnn requires normalization ('batchnorm' or 'groupnorm').")

        if self.stage_channels is not None:
            if not (1 <= len(self.stage_channels) <= 5):
                raise ValueError("stage_channels must contain between 1 and 5 stages.")
            if any(ch < 8 or ch > 512 for ch in self.stage_channels):
                raise ValueError("Each channel count in stage_channels must be in [8, 512].")

        return self


ExperimentConfig = TrainingConfig
