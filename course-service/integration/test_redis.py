"""Integration checks with a real, disposable Redis server."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
import pytest_asyncio
from testcontainers.community.redis import RedisContainer

from src.infrastructure.course_cache import RedisCourseCache, make_redis
from src.infrastructure.rate_limit import RedisSubmissionLimiter
from src.schemas.models import Course, CourseStatus


@pytest.fixture(scope="module")
def redis_url():
    with RedisContainer("redis:7-alpine") as container:
        host = container.get_container_host_ip()
        port = container.get_exposed_port(6379)
        yield f"redis://{host}:{port}/0"


@pytest_asyncio.fixture
async def client(redis_url):
    async with make_redis(redis_url) as redis:
        yield redis


@pytest.mark.asyncio
async def test_course_cache(client):
    now = datetime.now(UTC)
    course = Course(
        id=uuid4(),
        title="Python and FastAPI",
        description="Build and test a web service using FastAPI, Redis and SQLAlchemy.",
        professor_id=2,
        status=CourseStatus.PUBLISHED,
        created_at=now,
        updated_at=now,
    )
    cache = RedisCourseCache(client, ttl=60)
    key = f"course:{course.id}"

    assert await cache.get(course.id) is None
    await cache.put(course)
    assert await cache.get(course.id) == course
    assert 0 < await client.ttl(key) <= 60

    await cache.discard(course.id)
    assert await client.exists(key) == 0


@pytest.mark.asyncio
async def test_limit_per_user(client):
    limiter = RedisSubmissionLimiter(client, limit=2, window_seconds=60)
    count, ttl = await limiter.hit(3)
    assert count == 1 and 0 < ttl <= 60
    count, ttl = await limiter.hit(3)
    assert count == 2 and 0 < ttl <= 60
    count, ttl = await limiter.hit(4)
    assert count == 1 and 0 < ttl <= 60
