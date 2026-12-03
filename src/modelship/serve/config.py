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
    database_url: str | None = None
    persistence_mode: PersistenceMode = "serve_unrecorded"
    require_database_ready: bool = False
    require_signature: bool = False
    trust_policy_path: Path | None = None
    keys_dir: Path | None = None
    deployment_id: str | None = None
    log_level: str = "INFO"
    log_format: str = "json"

    @field_validator("package_dir", "trust_policy_path", "keys_dir", mode="before")
    @classmethod
    def _empty_to_none_path(cls, value: Any) -> Path | None:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return Path(str(value).strip())

    @field_validator("database_url", "deployment_id", mode="before")
    @classmethod
    def _empty_to_none_str(cls, value: Any) -> str | None:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return str(value).strip()
