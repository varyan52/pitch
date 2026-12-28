"""Lightweight, zero-dependency, thread-safe sliding-window rate limiter."""

import math
import os
import threading
import time
from collections import deque

from fastapi import HTTPException, Request

_PRUNE_INTERVAL_SECONDS = 300.0
_STALE_BUCKET_SECONDS = 3600.0


class SlidingWindowRateLimiter:
    """In-memory per-key sliding-window rate limiter with periodic stale-bucket pruning."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}
        self._last_seen: dict[str, float] = {}
        self._last_prune: float = time.monotonic()

    def _prune_locked(self, now: float) -> None:
        if now - self._last_prune <= _PRUNE_INTERVAL_SECONDS:
            return
        cutoff = now - _STALE_BUCKET_SECONDS
        stale_keys = [k for k, ts in self._last_seen.items() if ts < cutoff]
        for k in stale_keys:
            self._buckets.pop(k, None)
            self._last_seen.pop(k, None)
        self._last_prune = now

    def check(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        now = time.monotonic()
        with self._lock:
            self._prune_locked(now)
            dq = self._buckets.get(key)
            if dq is None:
                dq = deque()
                self._buckets[key] = dq
            cutoff = now - window_seconds
            while dq and dq[0] <= cutoff:
                dq.popleft()
            self._last_seen[key] = now
            if len(dq) >= limit:
                retry_after = max(1, math.ceil(window_seconds - (now - dq[0])))
                return False, retry_after
            dq.append(now)
            return True, 0

    def clear(self) -> None:
        with self._lock:
            self._buckets.clear()
            self._last_seen.clear()
            self._last_prune = time.monotonic()


limiter = SlidingWindowRateLimiter()


def client_ip(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _rate_limit_disabled() -> bool:
    return os.getenv("DISABLE_RATE_LIMIT", "").strip().lower() in ("1", "true", "yes")


def rate_limit(
    request: Request,
    bucket: str,
    limit: int,
    window_seconds: int = 60,
    subject: str | None = None,
) -> None:
    if _rate_limit_disabled():
        return
    key_subject = subject if subject is not None else client_ip(request)
    allowed, retry_after = limiter.check(f"{bucket}:{key_subject}", limit, window_seconds)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=f"Too many requests. Please try again in {retry_after} seconds.",
            headers={"Retry-After": str(retry_after)},
        )
