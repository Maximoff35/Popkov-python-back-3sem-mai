"""Asynchronous client for the external grading service."""

import asyncio

import httpx


class ExternalServiceError(Exception):
    """Base error for external grading failures."""


class ExternalServiceTimeout(ExternalServiceError):
    """External service did not respond in time."""


class ExternalServiceClient:
    """Async HTTP client with timeout and concurrency control."""

    def __init__(
        self,
        url: str,
        timeout: float = 2.0,
        max_concurrency: int = 3,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if timeout <= 0:
            raise ValueError("Timeout must be positive")

        if max_concurrency < 1:
            raise ValueError("Concurrency limit must be positive")

        self.url = url
        self.timeout = timeout

        self.semaphore = asyncio.Semaphore(max_concurrency)

        self.client = httpx.AsyncClient(
            timeout=timeout,
            transport=transport,
        )

    async def evaluate(self, content: str) -> int:
        """Send a solution to the grader and return its score."""

        async with self.semaphore:
            try:
                response = await asyncio.wait_for(
                    self.client.post(
                        self.url,
                        json={"content": content},
                    ),
                    timeout=self.timeout,
                )

                response.raise_for_status()

            except (asyncio.TimeoutError, httpx.TimeoutException) as exc:
                raise ExternalServiceTimeout("External grader timeout") from exc

            except httpx.HTTPError as exc:
                raise ExternalServiceError("External grader HTTP failure") from exc

            try:
                data = response.json()
                score = data["score"]

                if (
                    not isinstance(score, int)
                    or isinstance(score, bool)
                    or not 0 <= score <= 100
                ):
                    raise ValueError("Invalid score")

                return score

            except (ValueError, KeyError, TypeError) as exc:
                raise ExternalServiceError("Invalid external grader response") from exc

    async def close(self) -> None:
        """Close HTTP connections."""
        await self.client.aclose()
