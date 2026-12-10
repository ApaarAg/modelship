"""Environment-driven runtime settings for the ModelShip inference serving API."""

from pathlib import Path
from typing import Any

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from modelship.deploy.models import PersistenceMode


class ServingSettings(BaseSettings):
    """Configuration for the standalone FastAPI + ONNX Runtime inference server."""

    model_config = SettingsConfigDict(
        env_prefix="MODELSHIP_SERVE_",
        extra="ignore",
        case_sensitive=False,
    )

    package_dir: Path | None = None
    environment: str = "staging"
    host: str = "0.0.0.0"
    port: int = Field(default=8000, ge=1, le=65535)
    max_request_bytes: int = Field(default=5 * 1024 * 1024, ge=1024)
    max_batch_size: int = Field(default=32, ge=1)
    max_image_pixels: int = Field(default=25_000_000, ge=1024)
    database_url: str | None = None
    persistence_mode: PersistenceMode = "serve_unrecorded"
    require_database_ready: bool = False
    require_signature: bool = False
    trust_policy_path: Path | None = None
    keys_dir: Path | None = None
    deployment_id: str | None = None
    log_level: str = "INFO"
    log_format: str = "json"
    enable_metrics: bool = True
    metrics_window_size: int = Field(default=1024, ge=64, le=50000)
    throughput_window_seconds: float = Field(default=60.0, ge=1.0, le=3600.0)
    enable_monitoring_summaries: bool = True
    capture_prediction_outcomes: bool = True
    monitoring_auth_token: str | None = None
    reference_profile_path: Path | None = None

    @field_validator(
        "package_dir",
        "trust_policy_path",
        "keys_dir",
        "reference_profile_path",
        mode="before",
    )
    @classmethod
    def _empty_to_none_path(cls, value: Any) -> Path | None:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return Path(str(value).strip())

    @field_validator("database_url", "deployment_id", "monitoring_auth_token", mode="before")
    @classmethod
    def _empty_to_none_str(cls, value: Any) -> str | None:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return str(value).strip()
