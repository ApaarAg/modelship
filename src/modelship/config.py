"""Central environment-based configuration for ModelShip."""

from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from modelship.exceptions import ConfigError

Environment = Literal["development", "staging", "production", "test"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
LogFormat = Literal["console", "json"]


class ModelShipConfig(BaseSettings):
    """Runtime configuration loaded from environment variables and optional .env file."""

    model_config = SettingsConfigDict(
        env_prefix="MODELSHIP_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="forbid",
        case_sensitive=False,
    )

    env: Environment = "development"
    log_level: LogLevel = "INFO"
    log_format: LogFormat = "console"
    work_dir: Path = Path(".modelship")
    data_dir: Path = Path(".modelship") / "data"
    artifacts_dir: Path = Path(".modelship") / "artifacts"
    mlflow_tracking_uri: str | None = None
    mlflow_experiment_name: str = "modelship-pets"

    @property
    def resolved_mlflow_tracking_uri(self) -> str:
        """Return configured MLflow tracking URI or default local SQLite backend."""
        if self.mlflow_tracking_uri and self.mlflow_tracking_uri.strip():
            return self.mlflow_tracking_uri.strip()
        db_path = (self.work_dir / "mlflow.db").resolve().as_posix()
        return f"sqlite:///{db_path}"

    @field_validator("env", "log_format", mode="before")
    @classmethod
    def _normalize_lowercase(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalize_log_level(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip().upper()
        return value

    @field_validator("work_dir", "data_dir", "artifacts_dir", mode="before")
    @classmethod
    def _validate_non_empty_path(cls, value: Any) -> Path:
        if isinstance(value, Path):
            raw = str(value)
        elif isinstance(value, str):
            raw = value
        else:
            raise ValueError("Path value must be a string or Path.")

        if not raw.strip():
            raise ValueError("Directory path cannot be empty.")

        return Path(raw.strip()).expanduser()

    @property
    def required_directories(self) -> tuple[Path, ...]:
        """Return the tuple of workspace directories required by ModelShip."""
        return (self.work_dir, self.data_dir, self.artifacts_dir)


def load_config(env_file: Path | str | None = None) -> ModelShipConfig:
    """Load and validate ModelShip configuration.

    Args:
        env_file: Optional explicit path to a ``.env`` file. When provided,
            the file must exist or ``ConfigError`` is raised.

    Returns:
        Validated ``ModelShipConfig`` instance.

    Raises:
        ConfigError: If the explicit ``env_file`` is missing or validation fails.
    """
    try:
        if env_file is not None:
            env_path = Path(env_file)
            if not env_path.is_file():
                raise ConfigError(
                    f"Configuration file not found: {env_path}",
                    details={"env_file": str(env_path)},
                )
            return ModelShipConfig(_env_file=env_path)
        return ModelShipConfig()
    except ConfigError:
        raise
    except ValidationError as exc:
        error_fields = [".".join(str(part) for part in err.get("loc", ())) for err in exc.errors()]
        raise ConfigError(
            "Invalid ModelShip configuration.",
            details={"fields": error_fields, "errors": str(exc)},
        ) from exc
    except OSError as exc:
        raise ConfigError(
            f"Failed to read configuration: {exc}",
            details={"env_file": str(env_file) if env_file else None},
        ) from exc
