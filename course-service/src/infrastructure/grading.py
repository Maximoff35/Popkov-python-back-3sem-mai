"""HTTP grading adapter and background delivery of committed outbox records."""

import asyncio
import logging
from uuid import UUID

from src.application.errors import GradingDeferred, GradingTransient, GradingUnavailable
from src.application.grading import process_submission
from src.application.ports import Grader, SubmissionAccepted, UnitOfWorkFactory
from src.core.config import Settings
from src.core.external_client import (
    ExternalCircuitOpen,
    ExternalServiceClient,
    ExternalServiceError,
    ExternalTemporaryError,
)

logger = logging.getLogger(__name__)
POLL_INTERVAL = 0.05


def make_grader_client(settings: Settings, *, retries: int) -> ExternalServiceClient:
    """Let either the local HTTP client or Celery handle retries."""
    return ExternalServiceClient(
        url=settings.grader_url,
        timeout=settings.grader_timeout,
        max_concurrency=settings.grader_max_concurrency,
        retries=retries,
        backoff=settings.grader_backoff,
        breaker_threshold=settings.grader_breaker_threshold,
        breaker_cooldown=settings.grader_breaker_cooldown,
    )


class HttpGrader:
    """Adapt the existing HTTP client's failures to the grading port."""

    def __init__(self, client: ExternalServiceClient) -> None:
        self._client = client

    async def evaluate(self, content: str, *, submission_id: UUID | None = None) -> int:
        """Return a score or report that automatic grading is unavailable."""
        try:
            return await self._client.evaluate(content, submission_id=submission_id)
        except ExternalCircuitOpen as exc:
            raise GradingDeferred from exc
        except ExternalTemporaryError as exc:
            raise GradingTransient from exc
        except ExternalServiceError as exc:
            raise GradingUnavailable from exc

    async def close(self) -> None:
        """Close the HTTP resources used by this adapter."""
        await self._client.close()


class OutboxWorker:
    """Poll committed events and deliver them with bounded concurrency."""

    def __init__(
        self,
        unit_of_work: UnitOfWorkFactory,
        grader: Grader,
        max_concurrency: int,
        *,
        cooldown: float = 10.0,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._grader = grader
        self._max_concurrency = max_concurrency
        self._drain_lock = asyncio.Lock()
        self._cooldown = cooldown
        self._deferred = False

    async def drain(self) -> None:
        """Process one snapshot of pending events without overlapping another drain."""
        async with self._drain_lock:
            self._deferred = False
            async with self._unit_of_work() as transaction:
                pending = await transaction.repositories.outbox.list()

            for start in range(0, len(pending), self._max_concurrency):
                async with asyncio.TaskGroup() as group:
                    for event in pending[start : start + self._max_concurrency]:
                        group.create_task(self._deliver(event))
                if self._deferred:
                    break

    async def _deliver(self, event: SubmissionAccepted) -> None:
        try:
            await process_submission(self._unit_of_work, self._grader, event)
        except GradingDeferred:
            self._deferred = True
        # An unexpected error leaves the event pending for a later poll.
        except Exception:  # pylint: disable=broad-exception-caught
            logger.exception(
                "Could not process outbox submission %s", event.submission_id
            )

    async def run(self, stop: asyncio.Event) -> None:
        """Poll until shutdown and let the current work finish before closing."""
        while not stop.is_set():
            try:
                await self.drain()
            except Exception:  # pylint: disable=broad-exception-caught
                logger.exception("Could not poll the outbox")
                self._deferred = True
            try:
                delay = self._cooldown if self._deferred else POLL_INTERVAL
                await asyncio.wait_for(stop.wait(), timeout=delay)
            except TimeoutError:
                continue
