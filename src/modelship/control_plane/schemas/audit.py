"""Pydantic schemas for durable Control Plane audit logs."""

from typing import Any

from pydantic import BaseModel, ConfigDict


class AuditLogRecordSchema(BaseModel):
    """Append-only security and lifecycle audit log entry."""

    model_config = ConfigDict(extra="forbid")

    event_id: str
    actor_id: str
    actor_role: str | None = None
    action: str
    resource_type: str
    resource_id: str | None = None
    outcome: str
    reason: str | None = None
    request_id: str
    details: dict[str, Any]
    occurred_at: str
