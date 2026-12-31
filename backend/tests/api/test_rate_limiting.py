import asyncio
from datetime import UTC, datetime, timedelta

from sentinelai.api import rate_limiting
from sentinelai.repositories.rate_limits import (
    RateLimitStorageUnavailable,
    consume_rate_limit,
)


def test_database_rate_limit_is_shared_and_resets_after_window(api):
    async def verify():
        now = datetime(2030, 1, 1, tzinfo=UTC)
        key = "a" * 64
        allowed = [
            await consume_rate_limit(
                api.sessions,
                key=key,
                limit=2,
                now=now,
            ),
            await consume_rate_limit(
                api.sessions,
                key=key,
                limit=2,
                now=now + timedelta(seconds=1),
            ),
            await consume_rate_limit(
                api.sessions,
                key=key,
                limit=2,
                now=now + timedelta(seconds=2),
            ),
            await consume_rate_limit(
                api.sessions,
                key=key,
                limit=2,
                now=now + timedelta(seconds=61),
            ),
        ]
        return allowed

    assert asyncio.run(verify()) == [True, True, False, True]


def test_authentication_attempts_are_limited_and_store_failure_fails_closed(
    api, monkeypatch
):
    for _ in range(10):
        response = api.client.post(
            "/api/v1/auth/login",
            json={"email": "missing@example.com", "password": "nope"},
        )
        assert response.status_code == 401

    limited = api.client.post(
        "/api/v1/auth/login",
        json={"email": "missing@example.com", "password": "nope"},
    )
    assert limited.status_code == 429
    assert limited.headers["Retry-After"] == "60"

    async def unavailable(*args, **kwargs):
        raise RateLimitStorageUnavailable

    monkeypatch.setattr(rate_limiting, "consume_rate_limit", unavailable)
    failed_closed = api.client.post(
        "/api/v1/auth/login",
        json={"email": "missing@example.com", "password": "nope"},
    )
    assert failed_closed.status_code == 503
