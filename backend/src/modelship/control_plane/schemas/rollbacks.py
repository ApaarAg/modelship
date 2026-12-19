"""Pydantic schemas for Control Plane rollback authorization and execution."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from modelship.deploy.models import PersistenceMode


class CreateRollbackRequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_release_id: str = Field(..., min_length=1, max_length=128)
    target_environment: Literal["staging", "production"] = "staging"
    reason: str = Field(..., min_length=3, max_length=500)


class AuthorizeRollbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_release_id: str = Field(..., min_length=1, max_length=128)
    target_environment: Literal["staging", "production"] = "staging"
    reason: str = Field(..., min_length=3, max_length=500)
    approval_request_id: str | None = Field(default=None, min_length=1, max_length=128)
    confirm: bool = False


class ExecuteRollbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm: bool = False
    package_id: str | None = Field(default=None, min_length=1, max_length=128)
    mode: Literal["local-uvicorn", "docker-compose"] = "local-uvicorn"
    host: str = Field(default="127.0.0.1", min_length=1, max_length=128)
    port: int = Field(default=8000, ge=1, le=65535)
    persistence_mode: PersistenceMode = "serve_unrecorded"


class RollbackItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rollback_id: str
    target_environment: str
    current_active_release_id: str | None = None
    target_release_id: str
    previous_deployment_id: str | None = None
    executed_deployment_id: str | None = None
    auth_status: str
    execution_status: str
    requested_by: str
    approved_by: str
    executed_by: str | None = None
    reason: str
    authorization_sha256: str
    error_message: str | None = None
    payload: dict[str, Any]
    authorized_at: str
    executed_at: str | None = None
