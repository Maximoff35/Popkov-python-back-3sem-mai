"""Course cache contract without a running Redis server."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from src.infrastructure.course_cache import RedisCourseCache
from src.schemas.models import Course, CourseStatus


@pytest.fixture
def course():
    now = datetime.now(timezone.utc)
    return Course(
        id=uuid4(),
        title="Python web development",
        description="Learn web development with Python and FastAPI. " * 2,
        professor_id=2,
        status=CourseStatus.PUBLISHED,
        created_at=now,
        updated_at=now,
    )


@pytest.mark.asyncio
async def test_cache_round_trip(course):
    redis = AsyncMock()
    cache = RedisCourseCache(redis, ttl=17)
    key = f"course:{course.id}"
    redis.get.return_value = None
    assert await cache.get(course.id) is None
    redis.get.assert_awaited_once_with(key)

    await cache.put(course)
    redis.set.assert_awaited_once_with(key, course.model_dump_json(), ex=17)
    redis.get.return_value = redis.set.await_args.args[1]
    assert await cache.get(course.id) == course

    await cache.discard(course.id)
    redis.delete.assert_awaited_once_with(key)


@pytest.mark.asyncio
async def test_corrupt_or_unrelated_card_is_a_miss(course):
    redis = AsyncMock()
    cache = RedisCourseCache(redis, ttl=60)
    redis.get.return_value = "broken"
    assert await cache.get(course.id) is None
    redis.get.return_value = course.model_dump_json()
    assert await cache.get(uuid4()) is None


@pytest.mark.asyncio
async def test_cache_outage_does_not_break_database_operations(course):
    redis = AsyncMock()
    for operation in (redis.get, redis.set, redis.delete):
        operation.side_effect = RedisConnectionError("offline")
    cache = RedisCourseCache(redis, ttl=60)
    assert await cache.get(course.id) is None
    await cache.put(course)
    await cache.discard(course.id)


@pytest.mark.asyncio
async def test_disabled_cache_does_no_io(course):
    redis = AsyncMock()
    cache = RedisCourseCache(redis, ttl=60, enabled=False)
    assert await cache.get(course.id) is None
    await cache.put(course)
    await cache.discard(course.id)
    assert redis.mock_calls == []
