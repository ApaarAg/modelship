"""Authentication and user-management routes for the ModelShip Control Plane."""

from fastapi import APIRouter, Depends, Request, status

from modelship.control_plane.dependencies import (
    ControlPlaneState,
    enforce_auth_rate_limit,
    enforce_write_rate_limit,
    get_cp_state,
    require_session_factory,
)
from modelship.control_plane.repositories.audit_repo import AuditLogRepository
from modelship.control_plane.repositories.auth_repo import AuthRepository
from modelship.control_plane.schemas.auth import (
    CreateUserRequest,
    LoginRequest,
    LogoutResponse,
    RefreshRequest,
    TokenResponse,
    UserPublicResponse,
)
from modelship.control_plane.security.authorization import (
    AuthenticatedActor,
    get_current_actor,
    require_permission,
)
from modelship.control_plane.security.permissions import Permission
from modelship.control_plane.services.audit_service import AuditService
from modelship.control_plane.services.auth_service import AuthService, _to_public_user
from modelship.exceptions import ResourceNotFoundError

router = APIRouter(prefix="/v1/auth", tags=["authentication"])


def _build_auth_service(state: ControlPlaneState) -> AuthService:
    sf = require_session_factory(state)
    return AuthService(
        auth_repo=AuthRepository(sf),
        audit_service=AuditService(AuditLogRepository(sf)),
        jwt_secret=state.jwt_secret,
        jwt_issuer=state.settings.jwt_issuer,
        access_ttl_seconds=state.settings.access_token_ttl_seconds,
        refresh_ttl_seconds=state.settings.refresh_token_ttl_seconds,
    )


def _req_id(request: Request) -> str:
    return str(getattr(request.state, "request_id", "unknown"))


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client is not None else None


@router.post(
    "/login",
    response_model=TokenResponse,
    dependencies=[Depends(enforce_auth_rate_limit)],
)
def login(
    payload: LoginRequest,
    request: Request,
    state: ControlPlaneState = Depends(get_cp_state),  # noqa: B008
) -> TokenResponse:
    """Authenticate with username and password to receive JWT access & refresh tokens."""
    svc = _build_auth_service(state)
    return svc.login(
        username=payload.username,
        password=payload.password,
        request_id=_req_id(request),
        user_agent=request.headers.get("user-agent"),
        client_ip=_client_ip(request),
    )


@router.post(
    "/refresh",
    response_model=TokenResponse,
    dependencies=[Depends(enforce_auth_rate_limit)],
)
def refresh_tokens(
    payload: RefreshRequest,
    request: Request,
    state: ControlPlaneState = Depends(get_cp_state),  # noqa: B008
) -> TokenResponse:
    """Rotate refresh token and return a fresh short-lived access JWT."""
    svc = _build_auth_service(state)
    return svc.refresh(
        refresh_token=payload.refresh_token,
        request_id=_req_id(request),
        user_agent=request.headers.get("user-agent"),
        client_ip=_client_ip(request),
    )


@router.post("/logout", response_model=LogoutResponse)
def logout(
    request: Request,
    actor: AuthenticatedActor = Depends(get_current_actor),  # noqa: B008
    state: ControlPlaneState = Depends(get_cp_state),  # noqa: B008
) -> LogoutResponse:
    """Revoke the caller's active authentication session."""
    svc = _build_auth_service(state)
    revoked = svc.logout(
        session_id=actor.session_id,
        actor_id=actor.user_id,
        actor_role=actor.role,
        request_id=_req_id(request),
    )
    return LogoutResponse(revoked=revoked, session_id=actor.session_id)


@router.get("/me", response_model=UserPublicResponse)
def get_me(
    actor: AuthenticatedActor = Depends(get_current_actor),  # noqa: B008
    state: ControlPlaneState = Depends(get_cp_state),  # noqa: B008
) -> UserPublicResponse:
    """Return the authenticated caller's profile and RBAC role."""
    sf = require_session_factory(state)
    user = AuthRepository(sf).get_user_by_id(actor.user_id)
    if user is None:
        raise ResourceNotFoundError(f"User '{actor.user_id}' not found.")
    return _to_public_user(user)


@router.post(
    "/users",
    response_model=UserPublicResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_write_rate_limit)],
)
def create_user(
    payload: CreateUserRequest,
    request: Request,
    actor: AuthenticatedActor = Depends(require_permission(Permission.USERS_MANAGE)),  # noqa: B008
    state: ControlPlaneState = Depends(get_cp_state),  # noqa: B008
) -> UserPublicResponse:
    """Create a Control Plane user with an assigned RBAC role (approver only)."""
    svc = _build_auth_service(state)
    return svc.create_user(
        username=payload.username,
        password=payload.password,
        role=payload.role,
        email=payload.email,
        actor_id=actor.user_id,
        actor_role=actor.role,
        request_id=_req_id(request),
    )
