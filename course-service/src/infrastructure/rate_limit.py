"""Count submission requests per user across all API workers."""

import logging

from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)


# Counting and setting the expiry must stay in one atomic operation.
# pylint: disable-next=too-few-public-methods
class RedisSubmissionLimiter:
    """A fixed window starts with the first request from a user."""

    def __init__(
        self, client: Redis, limit: int, window_seconds: int, *, enabled: bool = True
    ) -> None:
        self._client = client
        self.limit = limit
        self._window_seconds = window_seconds
        self._enabled = enabled

    async def hit(self, user_id: int) -> tuple[int, int]:
        """Return the request count and the remaining wait in whole seconds."""
        if not self._enabled:
            return 0, 0
        key = f"rate:submissions:{user_id}"
        try:
            async with self._client.pipeline(transaction=True) as pipe:
                pipe.incr(key)
                pipe.expire(key, self._window_seconds, nx=True)
                pipe.pttl(key)
                count, _, remaining_ms = await pipe.execute()
        except RedisError:
            logger.warning("Redis unavailable, skipping submission rate limit")
            return 0, 0

        return int(count), max(1, (int(remaining_ms) + 999) // 1000)
