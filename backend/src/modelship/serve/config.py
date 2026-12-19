"""Environment-driven runtime settings for the ModelShip inference serving API."""

from pathlib import Path
from typing import Any, Self

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from modelship.deploy.models import PersistenceMode

_PLACEHOLDER_DB_PASSWORDS = frozenset(
    {"modelship_local_dev_pw", "changeme", "password", "postgres"}
)
_PLACEHOLDER_TOKENS = frozenset(
    {
        "modelship_local_dev_pw",
        "changeme",
        "replace-with-monitoring-token",
        "dev-only-monitoring-token",
        "secret",
    }
)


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
    cors_origins: list[str] = Field(default_factory=list)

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

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _parse_cors_origins(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return []
            if raw.startswith("["):
                import json

                loaded = json.loads(raw)
                return [str(v).strip() for v in loaded if str(v).strip()]
            return [part.strip() for part in raw.split(",") if part.strip()]
        if isinstance(value, (list, tuple)):
            return [str(v).strip() for v in value if str(v).strip()]
        raise ValueError("cors_origins must be a list or comma-separated string.")

    @model_validator(mode="after")
    def _validate_production_posture(self) -> Self:
        if self.environment.strip().lower() != "production":
            return self
        if not self.require_signature:
            raise ValueError(
                "MODELSHIP_SERVE_REQUIRE_SIGNATURE must be true in production environment."
            )
        if self.enable_metrics or self.enable_monitoring_summaries:
            tok = self.monitoring_auth_token
            if not tok:
                raise ValueError(
                    "MODELSHIP_SERVE_MONITORING_AUTH_TOKEN is required in production when "
                    "metrics or monitoring summaries are enabled."
                )
            if len(tok) < 16 or tok.lower() in _PLACEHOLDER_TOKENS:
                raise ValueError(
                    "MODELSHIP_SERVE_MONITORING_AUTH_TOKEN must be a non-placeholder secret "
                    "of at least 16 characters in production."
                )
        if self.database_url:
            from sqlalchemy.engine import make_url

            try:
                parsed_db = make_url(self.database_url)
            except Exception as exc:
                raise ValueError("Invalid MODELSHIP_SERVE_DATABASE_URL format.") from exc
            if parsed_db.password and parsed_db.password in _PLACEHOLDER_DB_PASSWORDS:
                raise ValueError(
                    "Placeholder database password is forbidden in production; "
                    "configure a strong unique database credential."
                )
        return self
