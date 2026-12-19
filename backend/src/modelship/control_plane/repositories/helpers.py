"""Shared query, timestamp, and pagination helpers for Control Plane repositories."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session


def utc_now() -> datetime:
    """Return current UTC datetime."""
    return datetime.now(tz=UTC)


def to_utc_iso(dt: datetime | None) -> str | None:
    """Serialize timezone-aware or naive datetime cleanly to UTC ISO-8601."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC).isoformat()
    return dt.astimezone(UTC).isoformat()


def parse_utc_dt(value: datetime | str) -> datetime:
    """Normalize a datetime or ISO-8601 string to timezone-aware UTC."""
    dt = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def execute_paginated_select(
    session: Session,
    stmt: Any,
    *,
    limit: int,
    offset: int,
) -> tuple[list[Any], int]:
    """Execute ``stmt`` with total count and deterministic ``limit``/``offset`` slice."""
    count_stmt = select(func.count()).select_from(stmt.order_by(None).subquery())
    total = int(session.scalar(count_stmt) or 0)
    rows = list(session.scalars(stmt.limit(limit).offset(offset)).all())
    return rows, total
