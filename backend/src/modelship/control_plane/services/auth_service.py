"""Authentication service managing scrypt login, refresh rotation, logout, and auditing."""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from modelship.control_plane.repositories.auth_repo import AuthRepository
from modelship.control_plane.repositories.helpers import parse_utc_dt
from modelship.control_plane.schemas.auth import TokenResponse, UserPublicResponse
from modelship.control_plane.security.authentication import (
    create_access_token,
    hash_password,
    hash_token,
    verify_password,
)
from modelship.control_plane.services.audit_service import AuditService
from modelship.exceptions import AuthenticationError

# Constant-cost scrypt dummy hash used to equalize login timing on unknown/inactive users
_DUMMY_SCRYPT_HASH = hash_password("modelship-timing-equalization-dummy")


def _to_public_user(user: dict[str, Any]) -> UserPublicResponse:
    return UserPublicResponse(
        user_id=user["user_id"],
        username=user["username"],
        email=user["email"],
        role=user["role"],
        is_active=bool(user["is_active"]),
        created_at=user["created_at"],
    )


class AuthService:
    """Orchestrates Control Plane login, refresh token rotation, logout, and user management."""

    def __init__(
        self,
        *,
        auth_repo: AuthRepository,
        audit_service: AuditService,
        jwt_secret: str,
        jwt_issuer: str,
        access_ttl_seconds: int,
        refresh_ttl_seconds: int,
    ) -> None:
        self._repo = auth_repo
        self._audit = audit_service
        self._jwt_secret = jwt_secret
        self._jwt_issuer = jwt_issuer
        self._access_ttl = access_ttl_seconds
        self._refresh_ttl = refresh_ttl_seconds

    def create_user(
        self,
        *,
        username: str,
        password: str,
        role: str,
        email: str | None = None,
        actor_id: str = "system",
        actor_role: str | None = None,
        request_id: str = "system",
    ) -> UserPublicResponse:
        """Create a Control Plane user with salted scrypt password digest."""
        pw_hash = hash_password(password)
        user = self._repo.create_user(
            username=username,
            password_hash=pw_hash,
            role=role,
            email=email,
        )
        self._audit.record(
            actor_id=actor_id,
            actor_role=actor_role,
            action="user.create",
            resource_type="user",
            resource_id=user["user_id"],
            outcome="SUCCESS",
            request_id=request_id,
            details={"username": username, "role": role},
        )
        return _to_public_user(user)

    def login(
        self,
        *,
        username: str,
        password: str,
        request_id: str,
        user_agent: str | None = None,
        client_ip: str | None = None,
    ) -> TokenResponse:
        """Verify credentials, persist refresh session, and mint JWT access token."""
        user = self._repo.get_user_by_username(username)
        stored_hash = user["password_hash"] if user is not None else _DUMMY_SCRYPT_HASH
        password_ok = verify_password(password, stored_hash)
        if user is None or not user["is_active"] or not password_ok:
            self._audit.record(
                actor_id=user["user_id"] if user else username,
                actor_role=user["role"] if user else None,
                action="auth.login",
                resource_type="session",
                resource_id=None,
                outcome="DENIED",
                reason="Invalid credentials or inactive account.",
                request_id=request_id,
                details={"username": username},
            )
            raise AuthenticationError("Invalid username or password.")

        raw_refresh = secrets.token_urlsafe(48)
        expires_at = datetime.now(tz=UTC) + timedelta(seconds=self._refresh_ttl)
        ip_digest = hashlib.sha256(client_ip.encode("utf-8")).hexdigest() if client_ip else None
        sess = self._repo.create_refresh_session(
            user_id=user["user_id"],
            token_hash=hash_token(raw_refresh),
            expires_at=expires_at,
            user_agent=user_agent,
            ip_hash=ip_digest,
        )
        access_token = create_access_token(
            user_id=user["user_id"],
            username=user["username"],
            role=user["role"],
            session_id=sess["session_id"],
            secret=self._jwt_secret,
            issuer=self._jwt_issuer,
            ttl_seconds=self._access_ttl,
        )
        self._audit.record(
            actor_id=user["user_id"],
            actor_role=user["role"],
            action="auth.login",
            resource_type="session",
            resource_id=sess["session_id"],
            outcome="SUCCESS",
            request_id=request_id,
            details={"username": user["username"]},
        )
        return TokenResponse(
            access_token=access_token,
            refresh_token=raw_refresh,
            expires_in=self._access_ttl,
            user=_to_public_user(user),
        )

    def refresh(
        self,
        *,
        refresh_token: str,
        request_id: str,
        user_agent: str | None = None,
        client_ip: str | None = None,
    ) -> TokenResponse:
        """Rotate an active refresh token cleanly and mint a fresh access JWT."""
        sess = self._repo.get_refresh_session_by_hash(hash_token(refresh_token))
        if sess is None or sess["revoked_at"] is not None:
            self._audit.record(
                actor_id="anonymous",
                actor_role=None,
                action="auth.refresh",
                resource_type="session",
                resource_id=sess["session_id"] if sess else None,
                outcome="DENIED",
                reason="Invalid or revoked refresh token.",
                request_id=request_id,
            )
            raise AuthenticationError("Invalid or revoked refresh token.")

        if parse_utc_dt(sess["expires_at"]) <= datetime.now(tz=UTC):
            self._repo.revoke_refresh_session(sess["session_id"])
            raise AuthenticationError("Refresh token has expired.")

        user = self._repo.get_user_by_id(sess["user_id"])
        if user is None or not user["is_active"]:
            self._repo.revoke_refresh_session(sess["session_id"])
            raise AuthenticationError("User account is inactive or no longer exists.")

        # Rotate refresh token atomically (conditional UPDATE prevents concurrent replay)
        if not self._repo.revoke_refresh_session(sess["session_id"]):
            self._audit.record(
                actor_id=user["user_id"],
                actor_role=user["role"],
                action="auth.refresh",
                resource_type="session",
                resource_id=sess["session_id"],
                outcome="DENIED",
                reason="Refresh session was already rotated or revoked.",
                request_id=request_id,
            )
            raise AuthenticationError("Invalid or revoked refresh token.")
        new_raw_refresh = secrets.token_urlsafe(48)
        new_expires = datetime.now(tz=UTC) + timedelta(seconds=self._refresh_ttl)
        ip_digest = hashlib.sha256(client_ip.encode("utf-8")).hexdigest() if client_ip else None
        new_sess = self._repo.create_refresh_session(
            user_id=user["user_id"],
            token_hash=hash_token(new_raw_refresh),
            expires_at=new_expires,
            user_agent=user_agent,
            ip_hash=ip_digest,
        )
        access_token = create_access_token(
            user_id=user["user_id"],
            username=user["username"],
            role=user["role"],
            session_id=new_sess["session_id"],
            secret=self._jwt_secret,
            issuer=self._jwt_issuer,
            ttl_seconds=self._access_ttl,
        )
        self._audit.record(
            actor_id=user["user_id"],
            actor_role=user["role"],
            action="auth.refresh",
            resource_type="session",
            resource_id=new_sess["session_id"],
            outcome="SUCCESS",
            request_id=request_id,
        )
        return TokenResponse(
            access_token=access_token,
            refresh_token=new_raw_refresh,
            expires_in=self._access_ttl,
            user=_to_public_user(user),
        )

    def logout(
        self,
        *,
        session_id: str,
        actor_id: str,
        actor_role: str,
        request_id: str,
    ) -> bool:
        """Revoke the active authentication session."""
        revoked = self._repo.revoke_refresh_session(session_id)
        self._audit.record(
            actor_id=actor_id,
            actor_role=actor_role,
            action="auth.logout",
            resource_type="session",
            resource_id=session_id,
            outcome="SUCCESS",
            request_id=request_id,
        )
        return revoked
