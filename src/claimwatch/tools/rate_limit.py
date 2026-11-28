"""Shared client-side rate limiter, disk cache, and Retry-After backoff helpers."""

from __future__ import annotations

import hashlib
import json
import random
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable


class RateLimitExceeded(RuntimeError):
    """Raised when the local hourly safety budget is exhausted."""


class RateLimiter:
    """Thread-safe rate limiter enforcing <= max_per_second (<= 5/s) and <= max_per_hour."""

    def __init__(
        self,
        *,
        max_per_second: float = 5.0,
        max_per_hour: int = 500,
        clock: Callable[[], float] | None = None,
        sleeper: Callable[[float], None] | None = None,
    ) -> None:
        if max_per_second <= 0 or max_per_second > 5.0:
            raise ValueError("max_per_second must be in (0, 5.0]")
        self.min_interval = 1.0 / max_per_second
        self.max_per_hour = max_per_hour
        self._clock = clock or time.monotonic
        self._sleeper = sleeper or time.sleep
        self._lock = threading.Lock()
        self._last_call: float | None = None
        self._hour_window: deque[float] = deque()

    def acquire(self) -> float:
        """Enforce hourly ceiling first, then sleep if needed to obey per-second limit. Returns slept seconds."""
        slept = 0.0
        with self._lock:
            now = self._clock()
            cutoff = now - 3600.0
            while self._hour_window and self._hour_window[0] < cutoff:
                self._hour_window.popleft()

            if len(self._hour_window) >= self.max_per_hour:
                raise RateLimitExceeded(
                    f"Client-side hourly limit reached ({self.max_per_hour} req/hour)"
                )

            if self._last_call is not None:
                elapsed = now - self._last_call
                if elapsed < self.min_interval:
                    wait_s = self.min_interval - elapsed
                    self._sleeper(wait_s)
                    slept += wait_s
                    now = self._clock()

            self._last_call = now
            self._hour_window.append(now)
        return slept


class DiskWebCache:
    """JSON disk cache keyed by sha256(namespace + key)."""

    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = cache_dir / "web"

    def _path_for(self, namespace: str, key: str) -> Path:
        digest = hashlib.sha256(f"{namespace}:{key}".encode("utf-8", errors="replace")).hexdigest()
        return self.cache_dir / f"{namespace}_{digest}.json"

    def get(self, namespace: str, key: str) -> Any | None:
        path = self._path_for(namespace, key)
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None

    def put(self, namespace: str, key: str, payload: Any) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path = self._path_for(namespace, key)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def parse_retry_after(header_value: str | None) -> float | None:
    """Parse numeric Retry-After seconds header safely."""
    if not header_value:
        return None
    try:
        val = float(header_value.strip())
        return max(0.0, min(val, 30.0))
    except ValueError:
        return None


def compute_backoff_seconds(
    attempt: int,
    *,
    retry_after: float | None = None,
    base: float = 1.0,
    cap: float = 16.0,
) -> float:
    if retry_after is not None:
        return retry_after
    exp = min(cap, base * (2 ** attempt))
    jitter = random.uniform(0.0, 0.35 * exp)
    return round(exp + jitter, 3)
