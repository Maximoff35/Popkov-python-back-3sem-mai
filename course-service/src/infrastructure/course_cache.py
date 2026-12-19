"""Redis stores short-lived copies of course cards."""

import logging
from uuid import UUID

from pydantic import ValidationError
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError

from src.schemas.models import Course

logger = logging.getLogger(__name__)


def make_redis(url: str) -> Redis:
    """Keep the wait for an optional cache short if Redis is offline."""
    return Redis.from_url(
        url,
        decode_responses=True,
        socket_connect_timeout=0.25,
        socket_timeout=0.25,
        retry=Retry(NoBackoff(), 0),
    )


class RedisCourseCache:
    """Treat unavailable or invalid entries as misses."""

    def __init__(self, client: Redis, ttl: int, *, enabled: bool = True) -> None:
        self._client = client
        self._ttl = ttl
        self._enabled = enabled

    async def get(self, course_id: UUID) -> Course | None:
        """Read a card only if it matches the requested course."""
        if not self._enabled:
            return None
        try:
            raw = await self._client.get(f"course:{course_id}")
            if raw is None:
                return None
            course = Course.model_validate_json(raw)
            return course if course.id == course_id else None
        except (RedisError, ValidationError, UnicodeDecodeError):
            logger.warning("Cannot read cached course %s", course_id)
            return None

    async def put(self, course: Course) -> None:
        """Write the card and set its expiration in one operation."""
        if not self._enabled:
            return
        try:
            await self._client.set(
                f"course:{course.id}", course.model_dump_json(), ex=self._ttl
            )
        except RedisError:
            logger.warning("Cannot cache course %s", course.id)

    async def discard(self, course_id: UUID) -> None:
        """Forget a stale card. On failure it will still expire."""
        if not self._enabled:
            return
        try:
            await self._client.delete(f"course:{course_id}")
        except RedisError:
            logger.warning("Cannot invalidate cached course %s", course_id)
