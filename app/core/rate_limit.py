import os
import time
import threading
from collections import defaultdict, deque

from fastapi import HTTPException, Request, status


class RateLimiter:
    """
    A simple in-memory sliding-window rate limiter, keyed by an arbitrary string
    (typically client IP + endpoint name).

    This is intentionally lightweight and dependency-free, which is the right
    tradeoff for a single-process demo deployment. It has two real limitations
    worth knowing about before using this pattern in production:
    1. State lives in process memory, so it resets on restart and doesn't share
       state across multiple worker processes/instances. A real multi-instance
       deployment needs a shared store (Redis, most commonly) instead.
    2. Keying by IP alone can be too coarse behind a shared NAT/proxy. A
       production setup typically also rate-limits by account/API key.
    """

    def __init__(self):
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str, max_requests: int, window_seconds: int):
        now = time.monotonic()
        with self._lock:
            bucket = self._hits[key]
            while bucket and bucket[0] < now - window_seconds:
                bucket.popleft()
            if len(bucket) >= max_requests:
                retry_after = int(window_seconds - (now - bucket[0])) + 1
                raise HTTPException(
                    status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Too many requests. Try again in {retry_after}s.",
                    headers={"Retry-After": str(retry_after)},
                )
            bucket.append(now)


_limiter = RateLimiter()


def rate_limit(max_requests: int, window_seconds: int, scope: str):
    """
    FastAPI dependency factory. Usage: Depends(rate_limit(5, 60, "login")) limits
    each client IP to 5 requests per 60s against this specific endpoint.

    Reads MINIDRIVE_DISABLE_RATE_LIMIT at call time (not import time) so tests
    can toggle it per-session via conftest.py; a dedicated test exercises the
    limiter's own logic directly against a fresh RateLimiter instance instead of
    relying on this global bypass, so the behavior itself still gets covered.
    """
    def dependency(request: Request):
        if os.environ.get("MINIDRIVE_DISABLE_RATE_LIMIT") == "true":
            return
        client_ip = request.client.host if request.client else "unknown"
        _limiter.check(f"{scope}:{client_ip}", max_requests, window_seconds)

    return dependency
