"""Transactional SQLAlchemy repository for Control Plane users and refresh sessions."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from modelship.control_plane.db import (
    ControlPlaneRefreshSessionORM,
    ControlPlaneUserORM,
)
from modelship.control_plane.repositories.helpers import parse_utc_dt, to_utc_iso, utc_now
from modelship.exceptions import ConflictError, PersistenceError


def _row_to_user_dict(row: ControlPlaneUserORM) -> dict[str, Any]:
    return {
        "user_id": row.user_id,
        "username": row.username,
        "email": row.email,
        "password_hash": row.password_hash,
        "role": row.role,
        "is_active": bool(row.is_active),
        "created_at": to_utc_iso(row.created_at) or "",
        "updated_at": to_utc_iso(row.updated_at) or "",
    }


def _row_to_session_dict(row: ControlPlaneRefreshSessionORM) -> dict[str, Any]:
    return {
        "session_id": row.session_id,
        "user_id": row.user_id,
        "token_hash": row.token_hash,
        "expires_at": to_utc_iso(row.expires_at) or "",
        "revoked_at": to_utc_iso(row.revoked_at),
        "created_at": to_utc_iso(row.created_at) or "",
        "user_agent": row.user_agent,
        "ip_hash": row.ip_hash,
    }


class AuthRepository:
    """Repository managing users and revocable refresh sessions."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def create_user(
        self,
        *,
        username: str,
        password_hash: str,
        role: str,
        email: str | None = None,
        user_id: str | None = None,
        is_active: bool = True,
    ) -> dict[str, Any]:
        now = utc_now()
        uid = user_id or f"usr_{uuid.uuid4().hex[:14]}"
        try:
            with self._session_factory() as session, session.begin():
                row = ControlPlaneUserORM(
                    user_id=uid,
                    username=username,
                    email=email,
                    password_hash=password_hash,
                    role=role,
                    is_active=is_active,
                    created_at=now,
                    updated_at=now,
                )
                session.add(row)
                session.flush()
                return _row_to_user_dict(row)
        except IntegrityError as exc:
            raise ConflictError(
                f"User '{username}' or email already exists.",
                details={"username": username},
            ) from exc
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed creating user '{username}'.") from exc

    def get_user_by_username(self, username: str) -> dict[str, Any] | None:
        try:
            with self._session_factory() as session:
                row = session.scalars(
                    select(ControlPlaneUserORM).where(ControlPlaneUserORM.username == username)
                ).first()
                return _row_to_user_dict(row) if row is not None else None
        except SQLAlchemyError as exc:
            raise PersistenceError("Failed querying user by username.") from exc

    def get_user_by_id(self, user_id: str) -> dict[str, Any] | None:
        try:
            with self._session_factory() as session:
                row = session.get(ControlPlaneUserORM, user_id)
                return _row_to_user_dict(row) if row is not None else None
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed loading user '{user_id}'.") from exc

    def create_refresh_session(
        self,
        *,
        user_id: str,
        token_hash: str,
        expires_at: datetime | str,
        user_agent: str | None = None,
        ip_hash: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        sid = f"ses_{uuid.uuid4().hex[:16]}"
        try:
            with self._session_factory() as session, session.begin():
                row = ControlPlaneRefreshSessionORM(
                    session_id=sid,
                    user_id=user_id,
                    token_hash=token_hash,
                    expires_at=parse_utc_dt(expires_at),
                    revoked_at=None,
                    created_at=now,
                    user_agent=user_agent[:256] if user_agent else None,
                    ip_hash=ip_hash,
                )
                session.add(row)
                session.flush()
                return _row_to_session_dict(row)
        except SQLAlchemyError as exc:
            raise PersistenceError("Failed persisting refresh session.") from exc

    def get_refresh_session_by_hash(self, token_hash: str) -> dict[str, Any] | None:
        try:
            with self._session_factory() as session:
                row = session.scalars(
                    select(ControlPlaneRefreshSessionORM).where(
                        ControlPlaneRefreshSessionORM.token_hash == token_hash
                    )
                ).first()
                return _row_to_session_dict(row) if row is not None else None
        except SQLAlchemyError as exc:
            raise PersistenceError("Failed loading refresh session.") from exc

    def revoke_refresh_session(self, session_id: str) -> bool:
        now = utc_now()
        try:
            with self._session_factory() as session, session.begin():
                result = session.execute(
                    update(ControlPlaneRefreshSessionORM)
                    .where(
                        ControlPlaneRefreshSessionORM.session_id == session_id,
                        ControlPlaneRefreshSessionORM.revoked_at.is_(None),
                    )
                    .values(revoked_at=now)
                )
                return int(result.rowcount or 0) == 1
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed revoking refresh session '{session_id}'.") from exc

    def revoke_all_user_sessions(self, user_id: str) -> int:
        now = utc_now()
        try:
            with self._session_factory() as session, session.begin():
                rows = session.scalars(
                    select(ControlPlaneRefreshSessionORM).where(
                        ControlPlaneRefreshSessionORM.user_id == user_id,
                        ControlPlaneRefreshSessionORM.revoked_at.is_(None),
                    )
                ).all()
                for row in rows:
                    row.revoked_at = now
                session.flush()
                return len(rows)
        except SQLAlchemyError as exc:
            raise PersistenceError("Failed revoking user refresh sessions.") from exc
