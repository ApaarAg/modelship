"""FastAPI dependencies enforcing JWT session validation, RBAC, and audit denials."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import Depends, Request

from modelship.control_plane.dependencies import ControlPlaneState, get_cp_state
from modelship.control_plane.repositories.audit_repo import AuditLogRepository
from modelship.control_plane.repositories.auth_repo import AuthRepository
from modelship.control_plane.repositories.helpers import parse_utc_dt
from modelship.control_plane.security.authentication import decode_access_token
from modelship.control_plane.security.permissions import Permission, Role, has_permission
from modelship.control_plane.services.audit_service import AuditService
from modelship.exceptions import AuthenticationError, PermissionDeniedError, PersistenceError


@dataclass(frozen=True, slots=True)
class AuthenticatedActor:
    """Verified caller identity and RBAC role extracted from Bearer JWT."""

    user_id: str
    username: str
    role: Role
    session_id: str


def _extract_bearer_token(request: Request) -> str:
    auth_header = request.headers.get("authorization", "")
    if not auth_header.lower().startswith("bearer "):
        raise AuthenticationError("Missing Bearer authentication token.")
    token = auth_header[7:].strip()
    if not token:
        raise AuthenticationError("Empty Bearer authentication token.")
    return token


def get_current_actor(
    request: Request,
    state: ControlPlaneState = Depends(get_cp_state),  # noqa: B008
) -> AuthenticatedActor:
    """Authenticate caller Bearer JWT, verify user is active, and ensure session not revoked."""
    token = _extract_bearer_token(request)
    decoded = decode_access_token(
        token,
        secret=state.jwt_secret,
        issuer=state.settings.jwt_issuer,
    )
    user_id = str(decoded["sub"])
    session_id = str(decoded["sid"])
    username = str(decoded["username"])

    if state.session_factory is None:
        raise PersistenceError("Control Plane database is not initialized.")

    auth_repo = AuthRepository(state.session_factory)
    user = auth_repo.get_user_by_id(user_id)
    if user is None or not user["is_active"]:
        raise AuthenticationError("User account is inactive or no longer exists.")

    # Verify the session referenced by `sid` was not logged out/revoked
    from modelship.control_plane.db import ControlPlaneRefreshSessionORM

    with state.session_factory() as session:
        sess_row = session.get(ControlPlaneRefreshSessionORM, session_id)
        if sess_row is None or sess_row.user_id != user_id:
            raise AuthenticationError("Authentication session is invalid.")
        if sess_row.revoked_at is not None:
            raise AuthenticationError("Authentication session has been revoked.")
        if parse_utc_dt(sess_row.expires_at) <= datetime.now(tz=UTC):
            raise AuthenticationError("Authentication session has expired.")

    db_role = user["role"]
    if db_role not in ("viewer", "operator", "approver"):
        raise AuthenticationError("User account has an unrecognized RBAC role.")

    return AuthenticatedActor(
        user_id=user["user_id"],
        username=user["username"] or username,
        role=db_role,  # type: ignore[arg-type]
        session_id=session_id,
    )


def require_permission(permission: Permission) -> Callable[..., AuthenticatedActor]:
    """Return a FastAPI dependency enforcing ``permission`` and auditing denials."""

    def _dependency(
        request: Request,
        actor: AuthenticatedActor = Depends(get_current_actor),  # noqa: B008
        state: ControlPlaneState = Depends(get_cp_state),  # noqa: B008
    ) -> AuthenticatedActor:
        if has_permission(actor.role, permission):
            return actor

        req_id = str(getattr(request.state, "request_id", "unknown"))
        if state.session_factory is not None:
            audit_svc = AuditService(AuditLogRepository(state.session_factory))
            audit_svc.record(
                actor_id=actor.user_id,
                actor_role=actor.role,
                action="authorization.denied",
                resource_type="endpoint",
                resource_id=request.url.path,
                outcome="DENIED",
                reason=f"Missing required permission: {permission.value}",
                request_id=req_id,
                details={"required_permission": permission.value, "method": request.method},
            )
        raise PermissionDeniedError(
            f"Role '{actor.role}' lacks required permission '{permission.value}'.",
            details={"required_permission": permission.value, "role": actor.role},
        )

    return _dependency
