"""Role-based access control (RBAC) definitions and permission mapping."""

from enum import StrEnum
from typing import Literal

Role = Literal["viewer", "operator", "approver"]


class Permission(StrEnum):
    """Fine-grained Control Plane permissions assigned per RBAC role."""

    EXPERIMENTS_READ = "experiments:read"
    MODELS_READ = "models:read"
    CANDIDATES_READ = "candidates:read"
    CANDIDATES_CREATE = "candidates:create"
    CANDIDATES_EVALUATE = "candidates:evaluate"
    RELEASES_READ = "releases:read"
    RELEASES_CREATE = "releases:create"
    RELEASES_VERIFY = "releases:verify"
    RELEASES_SIGN = "releases:sign"
    RELEASES_PROMOTE = "releases:promote"
    RELEASES_REVOKE = "releases:revoke"
    EXPORTS_READ = "exports:read"
    EXPORTS_CREATE = "exports:create"
    PACKAGES_READ = "packages:read"
    PACKAGES_CREATE = "packages:create"
    DEPLOYMENTS_READ = "deployments:read"
    DEPLOYMENTS_MANAGE = "deployments:manage"
    PREDICTIONS_READ = "predictions:read"
    MONITORING_READ = "monitoring:read"
    MONITORING_LABELS_WRITE = "monitoring:labels:write"
    MONITORING_EVALUATE = "monitoring:evaluate"
    ALERTS_READ = "alerts:read"
    ALERTS_RESOLVE = "alerts:resolve"
    ROLLBACKS_READ = "rollbacks:read"
    ROLLBACKS_AUTHORIZE = "rollbacks:authorize"
    ROLLBACKS_EXECUTE = "rollbacks:execute"
    AUDIT_READ = "audit:read"
    USERS_MANAGE = "users:manage"


_VIEWER_PERMISSIONS: frozenset[Permission] = frozenset(
    {
        Permission.EXPERIMENTS_READ,
        Permission.MODELS_READ,
        Permission.CANDIDATES_READ,
        Permission.RELEASES_READ,
        Permission.EXPORTS_READ,
        Permission.PACKAGES_READ,
        Permission.DEPLOYMENTS_READ,
        Permission.PREDICTIONS_READ,
        Permission.MONITORING_READ,
        Permission.ALERTS_READ,
        Permission.ROLLBACKS_READ,
    }
)

_OPERATOR_PERMISSIONS: frozenset[Permission] = _VIEWER_PERMISSIONS | frozenset(
    {
        Permission.CANDIDATES_CREATE,
        Permission.CANDIDATES_EVALUATE,
        Permission.RELEASES_CREATE,
        Permission.RELEASES_VERIFY,
        Permission.EXPORTS_CREATE,
        Permission.PACKAGES_CREATE,
        Permission.DEPLOYMENTS_MANAGE,
        Permission.MONITORING_LABELS_WRITE,
        Permission.MONITORING_EVALUATE,
        Permission.ALERTS_RESOLVE,
    }
)

_APPROVER_PERMISSIONS: frozenset[Permission] = _OPERATOR_PERMISSIONS | frozenset(
    {
        Permission.RELEASES_SIGN,
        Permission.RELEASES_PROMOTE,
        Permission.RELEASES_REVOKE,
        Permission.ROLLBACKS_AUTHORIZE,
        Permission.ROLLBACKS_EXECUTE,
        Permission.AUDIT_READ,
        Permission.USERS_MANAGE,
    }
)

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    "viewer": _VIEWER_PERMISSIONS,
    "operator": _OPERATOR_PERMISSIONS,
    "approver": _APPROVER_PERMISSIONS,
}


def has_permission(role: str, permission: Permission) -> bool:
    """Return True when ``role`` explicitly grants ``permission``."""
    perms = ROLE_PERMISSIONS.get(role)  # type: ignore[arg-type]
    if perms is None:
        return False
    return permission in perms
