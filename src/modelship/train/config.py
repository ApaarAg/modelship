"""Training configuration schema for ModelShip."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

DeviceOption = Literal["auto", "cpu", "cuda"]


class TrainingConfig(BaseModel):
    """Validated hyperparameters and runtime settings for ResNet18 training."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    data_dir: Path = Path(".modelship") / "data"
    run_dir: Path | None = None
    epochs: int = Field(default=10, ge=1)
    batch_size: int = Field(default=32, ge=1)
    learning_rate: float = Field(default=3e-4, gt=0.0)
    weight_decay: float = Field(default=1e-4, ge=0.0)
    seed: int = Field(default=42, ge=0)
    device: DeviceOption = "auto"
    num_workers: int = Field(default=0, ge=0)
    early_stopping_patience: int = Field(default=3, ge=1)
    use_amp: bool = True
    pretrained: bool = True
    num_classes: int = Field(default=37, ge=2)
    enable_mlflow: bool = True
    mlflow_experiment_name: str | None = None
    mlflow_tracking_uri: str | None = None
