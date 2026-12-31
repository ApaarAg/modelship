"""Durable audit logging service redacting secrets and persisting append-only events."""

from typing import Any

from modelship.control_plane.repositories.audit_repo import AuditLogRepository
from modelship.logging import get_logger

logger = get_logger("modelship.control_plane.audit")

_SENSITIVE_KEY_TOKENS = (
    "password",
    "secret",
    "token",
    "private_key",
    "authorization",
    "api_key",
    "credential",
    "passphrase",
    "cookie",
    "session_key",
)


def _redact_value(value: Any) -> Any:
    if isinstance(value, dict):
        clean: dict[str, Any] = {}
        for k, v in value.items():
            lk = str(k).lower()
            if any(tok in lk for tok in _SENSITIVE_KEY_TOKENS):
                clean[str(k)] = "[REDACTED]"
            else:
                clean[str(k)] = _redact_value(v)
        return clean
    if isinstance(value, (list, tuple)):
        return [_redact_value(item) for item in value]
    return value


def _sanitize_details(details: dict[str, Any] | None) -> dict[str, Any]:
    if not details:
        return {}
    return _redact_value(details)


class AuditService:
    """Coordinates append-only DB audit persistence and structured log emission."""

    def __init__(self, repo: AuditLogRepository | None) -> None:
        self._repo = repo

    def record(
        self,
        *,
        actor_id: str,
        actor_role: str | None,
        action: str,
        resource_type: str,
        resource_id: str | None,
        outcome: str,
        request_id: str,
        reason: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Persist an audit record cleanly without exposing credentials."""
        safe_details = _sanitize_details(details)
        logger.info(
            "control_plane_audit",
            extra={
                "actor_id": actor_id,
                "actor_role": actor_role,
                "action": action,
                "resource_type": resource_type,
                "resource_id": resource_id,
                "outcome": outcome,
                "request_id": request_id,
            },
        )
        if self._repo is None:
            return None
        return self._repo.append_event(
            actor_id=actor_id,
            actor_role=actor_role,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            outcome=outcome,
            request_id=request_id,
            reason=reason,
            details=safe_details,
        )
