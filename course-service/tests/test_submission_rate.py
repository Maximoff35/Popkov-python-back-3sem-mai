"""Exercise per-user submission limits without a Redis server."""

from unittest.mock import AsyncMock, MagicMock, call

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from src.infrastructure.rate_limit import RedisSubmissionLimiter
from tests import test_api

api_client = test_api.api_client


@pytest.fixture
def redis_pipe():
    redis, pipe = MagicMock(), MagicMock()
    redis.pipeline.return_value.__aenter__.return_value = pipe
    return redis, pipe


def test_sixth_post_is_limited_but_get_still_works(api_client, monkeypatch, redis_pipe):
    _, student, _, assignment = test_api.setup_scenario(api_client)
    path = f"/api/v1/assignments/{assignment['id']}/submissions"
    # Replay one request to avoid consuming the three distinct assignment attempts.
    auth = test_api.headers(student["id"], "student", post=True)
    body = {"content": "My solution"}
    redis, pipe = redis_pipe
    pipe.execute = AsyncMock(side_effect=[(i, i == 1, 12001) for i in range(1, 7)])
    limiter = RedisSubmissionLimiter(redis, limit=5, window_seconds=60)
    monkeypatch.setattr(api_client.app.state, "submission_limiter", limiter)

    for _ in range(5):
        assert api_client.post(path, headers=auth, json=body).status_code == 201
    blocked = api_client.post(path, headers=auth, json=body)
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "TOO_MANY_REQUESTS"
    assert blocked.headers["Retry-After"] == "13"

    response = api_client.get(path, headers=auth)
    assert response.status_code == 200
    assert len(response.json()["data"]) == 1
    assert pipe.execute.await_count == 6


@pytest.mark.asyncio
async def test_fixed_window_is_per_user_and_expiry_is_not_extended(redis_pipe):
    redis, pipe = redis_pipe
    pipe.execute = AsyncMock(side_effect=[(1, True, 60000), (1, True, 1)])
    limiter = RedisSubmissionLimiter(redis, limit=5, window_seconds=60)
    assert await limiter.hit(3) == (1, 60)
    assert await limiter.hit(4) == (1, 1)
    assert redis.pipeline.call_args_list == [call(transaction=True)] * 2
    keys = ["rate:submissions:3", "rate:submissions:4"]
    assert pipe.incr.call_args_list == [call(key) for key in keys]
    assert pipe.expire.call_args_list == [call(key, 60, nx=True) for key in keys]
    assert pipe.pttl.call_args_list == [call(key) for key in keys]


@pytest.mark.asyncio
async def test_redis_outage_does_not_block_submissions(redis_pipe):
    redis, pipe = redis_pipe
    pipe.execute = AsyncMock(side_effect=RedisConnectionError("offline"))
    limiter = RedisSubmissionLimiter(redis, limit=5, window_seconds=60)
    assert await limiter.hit(3) == (0, 0)
