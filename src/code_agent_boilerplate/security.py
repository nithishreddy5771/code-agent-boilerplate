"""A small per-client rate limiter for the HTTP surface."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable


class RateLimited(RuntimeError):
    """The client sent more requests than its window allows."""


class RateLimiter:
    """Count calls per key in a sliding window. In-process and per worker."""

    def __init__(
        self,
        max_calls: int,
        window_seconds: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_calls < 1:
            raise ValueError("max_calls must be at least 1")
        self.max_calls = max_calls
        self.window_seconds = window_seconds
        self._clock = clock
        self._calls: dict[str, deque[float]] = {}

    def check(self, key: str) -> None:
        """Record a call for ``key`` or raise :class:`RateLimited`."""
        now = self._clock()
        window = self._calls.setdefault(key, deque())
        while window and now - window[0] > self.window_seconds:
            window.popleft()
        if len(window) >= self.max_calls:
            raise RateLimited(f"More than {self.max_calls} requests in {self.window_seconds:.0f}s")
        window.append(now)
