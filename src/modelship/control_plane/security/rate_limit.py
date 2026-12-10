"""Bounded sliding-window rate limiter for authentication and sensitive Control Plane routes."""

import threading
import time
from collections import deque

from modelship.exceptions import RateLimitError


class SlidingWindowRateLimiter:
    """Thread-safe bounded sliding-window HTTP rate limiter."""

    def __init__(self, *, max_keys: int = 10000) -> None:
        self._max_keys = max(64, max_keys)
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def check(
        self,
        bucket_key: str,
        *,
        limit: int,
        window_seconds: int,
    ) -> None:
        """Record an event in ``bucket_key`` or raise ``RateLimitError`` when exceeded."""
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
            # Drop oldest entry deterministically if all buckets remain active
            oldest_key = next(iter(self._buckets))
            del self._buckets[oldest_key]
