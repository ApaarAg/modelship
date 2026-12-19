"""Validated configuration schema for ModelShip quality gates."""

import json
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from modelship.exceptions import QualityGateError


class QualityGateConfig(BaseModel):
    """Configurable quality thresholds for independent gate evaluation.

    Unspecified thresholds remain ``None`` (marked ``NOT_CONFIGURED``) rather
    than inventing default performance guarantees.
    """

    model_config = ConfigDict(extra="forbid")

    min_accuracy: float | None = Field(default=None, ge=0.0, le=1.0)
    min_macro_f1: float | None = Field(default=None, ge=0.0, le=1.0)
    min_weighted_f1: float | None = Field(default=None, ge=0.0, le=1.0)
    min_recall: float | None = Field(default=None, ge=0.0, le=1.0)
    max_model_size_mb: float | None = Field(default=None, gt=0.0)
    max_latency_ms: float | None = Field(default=None, gt=0.0)
    min_sample_count: int = Field(default=1, ge=1)
    custom_min_thresholds: dict[str, float] = Field(default_factory=dict)
    custom_max_thresholds: dict[str, float] = Field(default_factory=dict)

    def has_any_threshold(self) -> bool:
        """Return True when at least one quality threshold is configured."""
        standard = (
            self.min_accuracy,
            self.min_macro_f1,
            self.min_weighted_f1,
            self.min_recall,
            self.max_model_size_mb,
            self.max_latency_ms,
        )
        return (
            any(val is not None for val in standard)
            or bool(self.custom_min_thresholds)
            or bool(self.custom_max_thresholds)
        )

    def to_thresholds_dict(self) -> dict[str, float | None]:
        """Return a flat mapping of configured and unconfigured thresholds."""
        out: dict[str, float | None] = {
            "min_accuracy": self.min_accuracy,
            "min_macro_f1": self.min_macro_f1,
            "min_weighted_f1": self.min_weighted_f1,
            "min_recall": self.min_recall,
            "max_model_size_mb": self.max_model_size_mb,
            "max_latency_ms": self.max_latency_ms,
        }
        for key, val in sorted(self.custom_min_thresholds.items()):
            out[f"min_{key}"] = val
        for key, val in sorted(self.custom_max_thresholds.items()):
            out[f"max_{key}"] = val
        return out


def load_gate_config(path: Path | str) -> QualityGateConfig:
    """Load and validate a ``QualityGateConfig`` from a JSON or YAML file."""
    cfg_path = Path(path)
    if not cfg_path.is_file():
        raise QualityGateError(
            f"Quality-gate config file not found: {cfg_path}",
            details={"path": str(cfg_path)},
        )

    try:
        raw = cfg_path.read_text(encoding="utf-8")
        data = (
            yaml.safe_load(raw) if cfg_path.suffix.lower() in (".yaml", ".yml") else json.loads(raw)
        )
    except (OSError, yaml.YAMLError, json.JSONDecodeError) as exc:
        raise QualityGateError(
            f"Failed to parse quality-gate config '{cfg_path}': {exc}",
            details={"path": str(cfg_path)},
        ) from exc

    if not isinstance(data, dict):
        raise QualityGateError(
            f"Quality-gate config must be a JSON/YAML object: {cfg_path}",
            details={"path": str(cfg_path)},
        )

    try:
        return QualityGateConfig(**data)
    except ValidationError as exc:
        raise QualityGateError(
            f"Invalid quality-gate configuration in '{cfg_path}': {exc}",
            details={"path": str(cfg_path)},
        ) from exc
