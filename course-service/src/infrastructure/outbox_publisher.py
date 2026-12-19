"""Publish committed outbox records to Celery without holding SQL locks."""

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from time import monotonic

from src.application.ports import SubmissionAccepted, UnitOfWorkFactory

logger = logging.getLogger(__name__)
REPUBLISH_SECONDS = 60.0


class OutboxPublisher:
    """Throttle delivery locally. The database handles concurrent consumers."""

    def __init__(
        self, unit_of_work: UnitOfWorkFactory, send: Callable[[str], object]
    ) -> None:
        self._unit_of_work = unit_of_work
        self._send = send
        self._published_until: dict[SubmissionAccepted, float] = {}

    async def drain(self) -> None:
        """Retry lost messages until grading or a webhook removes the event."""
        async with self._unit_of_work() as tx:
            events = await tx.repositories.outbox.list()

        now = monotonic()
        self._published_until = {
            key: until for key, until in self._published_until.items() if until > now
        }
        for event in events:
            # A changed lease can become due before the previous throttle expires.
            if event in self._published_until:
                continue
            if event.lease_until and event.lease_until > datetime.now(UTC):
                continue
            # Celery's Redis producer is synchronous.
            await asyncio.to_thread(self._send, str(event.submission_id))
            self._published_until[event] = monotonic() + REPUBLISH_SECONDS

    async def run(self, stop: asyncio.Event) -> None:
        """A broker failure leaves the event ready to publish on the next poll."""
        while not stop.is_set():
            try:
                await self.drain()
                delay = 1
            except Exception:  # pylint: disable=broad-exception-caught
                logger.exception("Could not publish pending submissions")
                delay = 5
            try:
                await asyncio.wait_for(stop.wait(), timeout=delay)
            except TimeoutError:
                continue
