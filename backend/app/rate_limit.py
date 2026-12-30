"""Thread-safe in-memory sliding-window rate limiter (pure Python stdlib)."""

from __future__ import annotations

import threading
import time
from collections import deque


class SlidingWindowRateLimiter:
    """Tracks per-key request timestamps inside a rolling time window."""

    def __init__(self, enabled: bool = True, max_tracked_keys: int = 10000) -> None:
        self.enabled = enabled
        self.max_tracked_keys = max_tracked_keys
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def check(self, key: str, limit: int, window_seconds: float = 60.0) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        if not self.enabled or limit <= 0:
            return True, 0

        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            if len(self._buckets) > self.max_tracked_keys:
                self._prune_expired(cutoff)

            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = deque()
                self._buckets[key] = bucket

            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= limit:
                retry_after = max(1, int(window_seconds - (now - bucket[0])) + 1)
                return False, retry_after

            bucket.append(now)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()

    def _prune_expired(self, cutoff: float) -> None:
        empty_keys = [
            k for k, dq in self._buckets.items() if not dq or dq[-1] <= cutoff
        ]
        for k in empty_keys:
            del self._buckets[k]
