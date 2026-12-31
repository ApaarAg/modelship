"""Registered Pydantic schemas for durable background job payloads (no secrets allowed)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from modelship.exceptions import ContractValidationError

_FORBIDDEN_SECRET_KEYS = frozenset(
    {
        "password",
        "password_hash",
        "token",
        "access_token",
        "refresh_token",
        "jwt_secret",
        "secret",
        "private_key",
        "api_key",
    }
)


def _reject_secret_keys(data: Any) -> None:
    if isinstance(data, dict):
        for key, val in data.items():
            if str(key).lower() in _FORBIDDEN_SECRET_KEYS:
                raise ContractValidationError(
                    f"Job payload must not contain sensitive credential key {key!r}."
                )
            _reject_secret_keys(val)
    elif isinstance(data, list):
        for item in data:
            _reject_secret_keys(item)


class CandidateGateJobPayload(BaseModel):
    """Serializable payload for durable ``candidate_gate_evaluation`` execution."""

    model_config = ConfigDict(extra="forbid")

    candidate_id: str = Field(..., min_length=1, max_length=128)
    gate_config: dict[str, Any] = Field(default_factory=dict)
    device: Literal["auto", "cpu", "cuda"] = "auto"
    batch_size: int = Field(default=32, ge=1, le=512)
    num_workers: int = Field(default=0, ge=0, le=16)
    measure_latency: bool = False
    actor_id: str = Field(..., min_length=1, max_length=128)
    actor_role: str = Field(..., min_length=1, max_length=64)
    request_id: str = Field(default="", max_length=128)


JOB_PAYLOAD_REGISTRY: dict[str, type[BaseModel]] = {
    "candidate_gate_evaluation": CandidateGateJobPayload,
}


def validate_job_payload(job_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Validate ``payload`` against the registered schema for ``job_type``."""
    model_cls = JOB_PAYLOAD_REGISTRY.get(job_type)
    if model_cls is None:
        raise ContractValidationError(
            f"Unsupported durable job_type: {job_type!r}",
            details={"job_type": job_type},
        )
    _reject_secret_keys(payload)
    try:
        validated = model_cls.model_validate(payload)
    except ValidationError as exc:
        raise ContractValidationError(
            f"Invalid payload for job_type '{job_type}': {exc.error_count()} validation error(s).",
            details={"job_type": job_type},
        ) from exc
    return validated.model_dump(mode="json")
