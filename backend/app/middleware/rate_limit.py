"""In-memory sliding-window rate limiter.

State is per process: with several workers each enforces its own limit. It is applied
by a route dependency (so the key can be the authenticated user), not as middleware.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable

MAX_KEYS = 10_000


class RateLimiter:
    def __init__(self, window_seconds: float = 60, clock: Callable[[], float] = time.monotonic) -> None:
        self.window = window_seconds
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int) -> int:
        """Count one request. Returns 0 if allowed, else the seconds to wait."""
        with self._lock:
            now = self._clock()
            if len(self._hits) >= MAX_KEYS:
                self._prune(now)
            hits = self._hits.setdefault(key, deque())
            while hits and now - hits[0] >= self.window:
                hits.popleft()
            if len(hits) >= limit:
                return max(1, math.ceil(self.window - (now - hits[0])))
            hits.append(now)
            return 0

    def _prune(self, now: float) -> None:
        for key in [k for k, v in self._hits.items() if not v or now - v[-1] >= self.window]:
            del self._hits[key]
        if len(self._hits) >= MAX_KEYS:
            # Still full of active keys. Drop the least used tenth: clearing everything would
            # let a flood of new keys lift the block on a client that is being limited.
            quietest = sorted(self._hits, key=lambda k: (len(self._hits[k]), self._hits[k][-1]))
            for key in quietest[: max(1, MAX_KEYS // 10)]:
                del self._hits[key]
