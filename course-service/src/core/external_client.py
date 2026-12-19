"""Async HTTP adapter for grading and the lab's failure simulation service."""

import asyncio
from collections.abc import Awaitable, Callable
from time import monotonic, time
from typing import Literal
from uuid import UUID, uuid4

import httpx

from src.core.webhook import sign_event

RETRY_STATUSES = {408, 429, 500, 502, 503, 504}
MAX_BACKOFF = 2.0
SendRequest = Callable[[], Awaitable[httpx.Response]]


class ExternalServiceError(Exception):
    """The service failed or returned an invalid response."""


class ExternalTemporaryError(ExternalServiceError):
    """The operation can be retried after a short delay."""


class ExternalServiceTimeout(ExternalTemporaryError):
    """The last attempt timed out."""


class ExternalCircuitOpen(ExternalServiceError):
    """The service is cooling down or another call is testing recovery."""


class CircuitBreaker:
    """Track failed calls for one service on the application's event loop."""

    def __init__(self, threshold: int, cooldown: float) -> None:
        if threshold < 1 or cooldown <= 0:
            raise ValueError("Circuit threshold and cooldown must be positive")
        self.state: Literal["CLOSED", "OPEN", "HALF_OPEN"] = "CLOSED"
        self._threshold = threshold
        self._cooldown = cooldown
        self._failures = 0
        self._retry_at = 0.0
        self._generation = 0

    def enter(self) -> int:
        """Reserve the only recovery probe without yielding to another task."""
        if self.state == "OPEN" and monotonic() >= self._retry_at:
            self.state = "HALF_OPEN"
        elif self.state != "CLOSED":
            raise ExternalCircuitOpen("External service circuit is open")
        return self._generation

    def check(self, generation: int) -> None:
        """Reject a queued attempt if another call has opened the circuit."""
        if generation != self._generation:
            raise ExternalCircuitOpen("Circuit opened while waiting")

    def finish(self, generation: int, *, available: bool) -> None:
        """Count each logical call once and ignore results from older calls."""
        if generation != self._generation:
            return
        if available:
            self._failures = 0
            self.state = "CLOSED"
            return
        self._failures += 1
        if self.state == "HALF_OPEN" or self._failures >= self._threshold:
            self._generation += 1
            self.state = "OPEN"
            self._retry_at = monotonic() + self._cooldown


def _transient(error: Exception) -> bool:
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code in RETRY_STATUSES
    return isinstance(
        error,
        (
            TimeoutError,
            ConnectionError,
            httpx.TimeoutException,
            httpx.NetworkError,
            httpx.RemoteProtocolError,
        ),
    )


def _score(response: httpx.Response) -> int:
    try:
        score = response.json()["score"]
        if (
            not isinstance(score, int)
            or isinstance(score, bool)
            or not 0 <= score <= 100
        ):
            raise ValueError("Invalid score")
        return score
    except (ValueError, KeyError, TypeError) as exc:
        raise ExternalServiceError("Invalid external grader response") from exc


class ExternalServiceClient:
    """Share an HTTP pool, concurrency limit and circuit per service."""

    # Keep the original constructor and expose retry settings by name only.
    # pylint: disable-next=too-many-arguments
    def __init__(
        self,
        url: str,
        timeout: float = 2.0,
        max_concurrency: int = 3,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        retries: int = 2,
        backoff: float = 0.1,
        breaker_threshold: int = 3,
        breaker_cooldown: float = 10.0,
    ) -> None:
        if timeout <= 0 or max_concurrency < 1:
            raise ValueError("Timeout and concurrency limit must be positive")
        if retries < 0 or backoff < 0:
            raise ValueError("Retries and backoff cannot be negative")

        self.url = url
        self.timeout = timeout
        self.retries = retries
        self.backoff = backoff
        self.breaker = CircuitBreaker(breaker_threshold, breaker_cooldown)
        self.semaphore = asyncio.Semaphore(max_concurrency)
        # Windows proxy settings may also route loopback traffic to a proxy.
        local = httpx.URL(url).host in {"127.0.0.1", "::1", "localhost"}
        self.client = httpx.AsyncClient(
            timeout=timeout, transport=transport, trust_env=not local
        )

    async def _request(self, send: SendRequest) -> httpx.Response:
        generation = self.breaker.enter()
        probing = self.breaker.state == "HALF_OPEN"
        remaining = 0 if probing else self.retries
        delay = min(self.backoff, MAX_BACKOFF)
        while True:
            try:
                async with self.semaphore:
                    self.breaker.check(generation)
                    async with asyncio.timeout(self.timeout):
                        response = await send()
                    response.raise_for_status()
            except asyncio.CancelledError:
                if probing:
                    self.breaker.finish(generation, available=False)
                raise
            except (TimeoutError, ConnectionError, httpx.HTTPError) as exc:
                transient = _transient(exc)
                if transient and remaining:
                    # Release the bulkhead before sleeping between attempts.
                    remaining -= 1
                    await asyncio.sleep(delay)
                    delay = min(delay * 2, MAX_BACKOFF)
                    continue
                self.breaker.finish(generation, available=not transient)
                if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
                    raise ExternalServiceTimeout("External service timeout") from exc
                if transient:
                    raise ExternalTemporaryError("Temporary external failure") from exc
                raise ExternalServiceError("External service HTTP failure") from exc
            self.breaker.finish(generation, available=True)
            return response

    async def evaluate(self, content: str, *, submission_id: UUID | None = None) -> int:
        """Send a solution with the same idempotency key on every attempt."""
        headers = {"Idempotency-Key": str(submission_id or uuid4())}
        if submission_id is not None:
            headers["X-Submission-Id"] = str(submission_id)

        response = await self._request(
            lambda: self.client.post(
                self.url, json={"content": content}, headers=headers
            )
        )
        return _score(response)

    async def probe(self, params: dict[str, str] | None = None) -> int:
        """Exercise the same HTTP policy against the lab's GET endpoint."""
        response = await self._request(lambda: self.client.get(self.url, params=params))
        return response.status_code

    async def deliver_grade(self, body: bytes, secret: str) -> bool:
        """Sign each delivery attempt. Return the receiver's duplicate flag."""

        async def send() -> httpx.Response:
            timestamp = str(int(time()))
            headers = {
                "Content-Type": "application/json",
                "X-Webhook-Timestamp": timestamp,
                "X-Webhook-Signature": sign_event(secret, timestamp, body),
            }
            return await self.client.post(self.url, content=body, headers=headers)

        response = await self._request(send)
        try:
            duplicate = response.json()["duplicate"]
            if not isinstance(duplicate, bool):
                raise ValueError("Expected a boolean")
            return duplicate
        except (ValueError, KeyError, TypeError) as exc:
            raise ExternalServiceError("Invalid webhook acknowledgement") from exc

    async def close(self) -> None:
        """Close the shared HTTP connection pool."""
        await self.client.aclose()
