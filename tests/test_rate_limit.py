import time

from fastapi import HTTPException
from app.core.rate_limit import RateLimiter


def test_allows_requests_under_the_limit():
    limiter = RateLimiter()
    for _ in range(5):
        limiter.check("key", max_requests=5, window_seconds=60)  # should not raise


def test_blocks_requests_over_the_limit():
    limiter = RateLimiter()
    for _ in range(5):
        limiter.check("key", max_requests=5, window_seconds=60)

    try:
        limiter.check("key", max_requests=5, window_seconds=60)
        assert False, "expected the 6th request to be rate-limited"
    except HTTPException as exc:
        assert exc.status_code == 429
        assert "Retry-After" in exc.headers


def test_different_keys_are_independent():
    limiter = RateLimiter()
    for _ in range(5):
        limiter.check("key-a", max_requests=5, window_seconds=60)

    limiter.check("key-b", max_requests=5, window_seconds=60)  # different key, should not raise


def test_old_requests_age_out_of_the_window():
    limiter = RateLimiter()
    for _ in range(3):
        limiter.check("key", max_requests=3, window_seconds=1)

    time.sleep(1.1)
    limiter.check("key", max_requests=3, window_seconds=1)  # window expired, should not raise


def test_rate_limit_dependency_can_be_bypassed_for_tests(client):
    """
    Confirms the general test-suite bypass (set in conftest.py) actually works:
    far more than the login endpoint's real limit (10/60s) succeeds here without
    hitting a 429, which is what lets the rest of the suite run at full volume.
    """
    for i in range(15):
        resp = client.post("/api/auth/login", json={"username": "nobody", "password": "wrongpass"})
        assert resp.status_code == 401  # real auth failure, not 429 rate-limited
