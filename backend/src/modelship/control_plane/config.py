"""Environment-driven settings for the ModelShip Control Plane API."""

from pathlib import Path
from typing import Any, Literal, Self

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

EnvironmentName = Literal["development", "staging", "production", "test"]


class ControlPlaneSettings(BaseSettings):
    """Configuration for the standalone FastAPI Control Plane (`MODELSHIP_CP_*`)."""

    model_config = SettingsConfigDict(
        env_prefix="MODELSHIP_CP_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    environment: EnvironmentName = "development"
    host: str = "127.0.0.1"
    port: int = Field(default=8001, ge=1, le=65535)
    log_level: str = "INFO"
    log_format: Literal["console", "json"] = "json"

    database_url: str | None = None
    work_dir: Path | None = None
    data_dir: Path | None = None
    artifacts_dir: Path | None = None
    keys_dir: Path | None = None
    trust_policy_path: Path | None = None
    mlflow_tracking_uri: str | None = None

    # Request limits & CORS
    max_request_bytes: int = Field(default=2 * 1024 * 1024, ge=1024)
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173"])
    cors_allow_credentials: bool = True

    # Authentication & RBAC
    jwt_secret: str | None = None
    jwt_secret_file: Path | None = None
    jwt_issuer: str = "modelship-control-plane"
    access_token_ttl_seconds: int = Field(default=900, ge=60, le=86400)
    refresh_token_ttl_seconds: int = Field(default=7 * 86400, ge=300, le=90 * 86400)

    # Rate limiting (sliding window counters)
    auth_rate_limit_requests: int = Field(default=20, ge=1, le=10000)
    auth_rate_limit_window_seconds: int = Field(default=60, ge=1, le=3600)
    write_rate_limit_requests: int = Field(default=120, ge=1, le=50000)
    write_rate_limit_window_seconds: int = Field(default=60, ge=1, le=3600)

    # Background job workers (Stage 5+ long-running evaluations/exports)
    job_max_workers: int = Field(default=2, ge=1, le=16)

    # Server-controlled authorization & separation-of-duties (SoD) policy
    authorization_policy_mode: Literal["solo", "team"] = "team"
    require_distinct_approver: bool = True
    approval_request_ttl_seconds: int = Field(default=86400, ge=60, le=30 * 86400)

    @field_validator(
        "work_dir",
        "data_dir",
        "artifacts_dir",
        "keys_dir",
        "trust_policy_path",
        "jwt_secret_file",
        mode="before",
    )
    @classmethod
    def _empty_to_none_path(cls, value: Any) -> Path | None:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return Path(str(value).strip()).expanduser()

    @field_validator("database_url", "mlflow_tracking_uri", "jwt_secret", mode="before")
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
    def _validate_security_posture(self) -> Self:
        if self.cors_allow_credentials and "*" in self.cors_origins:
            raise ValueError(
                "Wildcard CORS origin '*' is forbidden when cors_allow_credentials=True."
            )
        _placeholder_secrets = {
            "replace-with-random-32plus-char-control-plane-secret",
            "dev-only-control-plane-jwt-secret-32chars!",
            "changeme-changeme-changeme-changeme",
            "secret-secret-secret-secret-secret",
            "password-password-password-password",
            "modelship_local_dev_pw",
        }
        _placeholder_db_passwords = {
            "modelship_local_dev_pw",
            "changeme",
            "password",
            "postgres",
        }
        for origin in self.cors_origins:
            if origin == "*":
                continue
            if not (origin.startswith("http://") or origin.startswith("https://")):
                raise ValueError(f"CORS origin {origin!r} must use http:// or https:// scheme.")
            if "*" in origin:
                raise ValueError(f"Wildcard CORS origin {origin!r} is not allowed.")
        if self.environment in ("staging", "production"):
            if self.jwt_secret is None and self.jwt_secret_file is None:
                raise ValueError(
                    "MODELSHIP_CP_JWT_SECRET or MODELSHIP_CP_JWT_SECRET_FILE is required in "
                    f"{self.environment!r} environment."
                )
            if (
                self.jwt_secret is None
                and self.jwt_secret_file is not None
                and not self.jwt_secret_file.is_file()
            ):
                raise ValueError("MODELSHIP_CP_JWT_SECRET_FILE does not exist or is not a file.")
            resolved_secret = self.resolve_jwt_secret(allow_dev_ephemeral=False)
            if len(resolved_secret) < 32:
                raise ValueError("JWT secret must be at least 32 characters in staging/production.")
            if resolved_secret in _placeholder_secrets:
                raise ValueError(
                    "Placeholder JWT secret is forbidden in staging/production; "
                    "configure a unique high-entropy secret."
                )
            if len(set(resolved_secret)) < 6:
                raise ValueError(
                    "Low-entropy JWT secret is forbidden in staging/production; "
                    "configure a unique high-entropy secret."
                )
            if self.authorization_policy_mode == "team" and not self.require_distinct_approver:
                raise ValueError(
                    "Team authorization policy requires require_distinct_approver=True in "
                    f"{self.environment!r} environment."
                )
        if self.environment == "production" and self.database_url:
            from sqlalchemy.engine import make_url

            try:
                parsed_db = make_url(self.database_url)
            except Exception as exc:
                raise ValueError("Invalid MODELSHIP_CP_DATABASE_URL format.") from exc
            if parsed_db.password and parsed_db.password in _placeholder_db_passwords:
                raise ValueError(
                    "Placeholder database password is forbidden in production; "
                    "configure a strong unique database credential."
                )
        return self

    def resolve_jwt_secret(self, *, allow_dev_ephemeral: bool = False) -> str:
        """Resolve configured JWT secret or safe dev-only process-local secret."""
        if self.jwt_secret is not None:
            return self.jwt_secret
        if self.jwt_secret_file is not None and self.jwt_secret_file.is_file():
            secret = self.jwt_secret_file.read_text(encoding="utf-8").strip()
            if secret:
                return secret
        if allow_dev_ephemeral and self.environment in ("development", "test"):
            return ""
        raise ValueError("JWT signing secret is not configured.")
