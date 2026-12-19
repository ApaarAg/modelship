"""Atomic sliding-window rate limiter backed by PostgreSQL (with in-memory fallback)."""

from __future__ import annotations

import threading
import time
from collections import deque
from datetime import timedelta

from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from modelship.control_plane.db import ControlPlaneRateLimitEventORM
from modelship.control_plane.repositories.helpers import utc_now
from modelship.exceptions import PersistenceError, RateLimitError


class SlidingWindowRateLimiter:
    """Shared DB-backed sliding-window HTTP rate limiter (fails closed on DB outage)."""

    def __init__(
        self,
        *,
        max_keys: int = 10000,
        session_factory: sessionmaker[Session] | None = None,
    ) -> None:
        self._max_keys = max(64, max_keys)
        self._session_factory = session_factory
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def check(
        self,
        bucket_key: str,
        *,
        limit: int,
        window_seconds: int,
        session_factory: sessionmaker[Session] | None = None,
    ) -> None:
        """Record an event in ``bucket_key`` or raise ``RateLimitError`` when exceeded."""
        sf = session_factory if session_factory is not None else self._session_factory
        if sf is not None:
            self._check_db(sf, bucket_key, limit=limit, window_seconds=window_seconds)
            return
        self._check_memory(bucket_key, limit=limit, window_seconds=window_seconds)

    def _check_db(
        self,
        sf: sessionmaker[Session],
        bucket_key: str,
        *,
        limit: int,
        window_seconds: int,
    ) -> None:
        now = utc_now()
        cutoff = now - timedelta(seconds=max(1, int(window_seconds)))
        safe_key = bucket_key[:256]
        try:
            with sf() as session, session.begin():
                bind = session.get_bind()
                if bind is not None and bind.dialect.name == "postgresql":
                    # Transaction-scoped per-bucket lock ensures atomic check-and-insert
                    # across multiple Control Plane worker processes and replicas.
                    session.execute(
                        text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
                        {"key": safe_key},
                    )

                session.execute(
                    delete(ControlPlaneRateLimitEventORM).where(
                        ControlPlaneRateLimitEventORM.bucket_key == safe_key,
                        ControlPlaneRateLimitEventORM.created_at <= cutoff,
                    )
                )
                count = session.execute(
                    select(func.count(ControlPlaneRateLimitEventORM.event_id)).where(
                        ControlPlaneRateLimitEventORM.bucket_key == safe_key,
                        ControlPlaneRateLimitEventORM.created_at > cutoff,
                    )
                ).scalar_one()
                if int(count) >= limit:
                    raise RateLimitError(
                        "Too many requests; rate limit exceeded.",
                        details={"window_seconds": window_seconds, "limit": limit},
                    )
                session.add(
                    ControlPlaneRateLimitEventORM(
                        bucket_key=safe_key,
                        created_at=now,
                    )
                )
        except RateLimitError:
            raise
        except SQLAlchemyError as exc:
            raise PersistenceError(
                "Rate-limit backend unavailable; request rejected to protect limits."
            ) from exc

    def _check_memory(
        self,
        bucket_key: str,
        *,
        limit: int,
        window_seconds: int,
    ) -> None:
        now = time.monotonic()
        cutoff = now - float(window_seconds)
        with self._lock:
            dq = self._buckets.get(bucket_key)
            if dq is None:
                if len(self._buckets) >= self._max_keys:
                    self._evict_stale_locked(cutoff)
                dq = deque()
                self._buckets[bucket_key] = dq

            while dq and dq[0] <= cutoff:
                dq.popleft()

            if len(dq) >= limit:
                raise RateLimitError(
                    "Too many requests; rate limit exceeded.",
                    details={"window_seconds": window_seconds, "limit": limit},
                )
            dq.append(now)

    def _evict_stale_locked(self, cutoff: float) -> None:
        stale = [k for k, q in self._buckets.items() if not q or q[-1] <= cutoff]
        for k in stale:
            del self._buckets[k]
        if len(self._buckets) >= self._max_keys:
            oldest_key = next(iter(self._buckets))
            del self._buckets[oldest_key]
