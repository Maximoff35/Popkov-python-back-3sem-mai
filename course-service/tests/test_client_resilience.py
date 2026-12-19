"""Check the HTTP failure policy without a network or real retry delays."""

import asyncio
import json
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, call
from uuid import uuid4

import httpx
import pytest

from src.core import external_client
from src.core.external_client import (
    ExternalCircuitOpen,
    ExternalServiceClient,
    ExternalServiceError,
    ExternalServiceTimeout,
)

pytestmark = pytest.mark.asyncio


@asynccontextmanager
async def mock_client(handler, **options):
    """Use one client and breaker for every request in a test scenario."""
    client = ExternalServiceClient(
        "http://testserver/", transport=httpx.MockTransport(handler), **options
    )
    try:
        yield client
    finally:
        await client.close()


@pytest.mark.parametrize("status", [408, 429, 500, 502, 503, 504])
async def test_retry_reuses_submission_key(status):
    """A repeated POST represents the original submission."""
    submission_id = uuid4()
    send = AsyncMock(
        side_effect=[httpx.Response(status), httpx.Response(200, json={"score": 0})]
    )
    async with mock_client(send, backoff=0) as client:
        assert await client.evaluate("answer", submission_id=submission_id) == 0
    assert send.await_count == 2
    for args in send.await_args_list:
        request = args.args[0]
        assert request.method == "POST"
        assert json.loads(request.content) == {"content": "answer"}
        assert request.headers["Idempotency-Key"] == str(submission_id)
        assert request.headers["X-Submission-Id"] == str(submission_id)


@pytest.mark.parametrize("status", [400, 401, 403, 404, 409, 422, 501])
async def test_permanent_error_is_not_retried(status):
    """A non-retryable response does not disable the service for other users."""
    send = AsyncMock(return_value=httpx.Response(status))
    async with mock_client(send, breaker_threshold=1, backoff=0) as client:
        with pytest.raises(ExternalServiceError) as error:
            await client.probe()
        assert isinstance(error.value.__cause__, httpx.HTTPStatusError)
        assert client.breaker.state == "CLOSED"
    send.assert_awaited_once()


@pytest.mark.parametrize(
    "content",
    [b"broken", b"{}", b"null", b'{"score":true}', b'{"score":-1}', b'{"score":101}'],
)
async def test_invalid_grade_is_not_retried(content):
    """Invalid JSON and out-of-contract scores are terminal errors."""
    send = AsyncMock(return_value=httpx.Response(200, content=content))
    async with mock_client(send, backoff=0) as client:
        with pytest.raises(ExternalServiceError, match="Invalid external grader"):
            await client.evaluate("answer")
    send.assert_awaited_once()


async def test_probe_retries_network_failures_with_capped_backoff(monkeypatch):
    """The GET endpoint accepts an empty success response after network errors."""
    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleep)
    send = AsyncMock(
        side_effect=[
            httpx.ConnectError("refused"),
            httpx.ReadTimeout("too slow"),
            httpx.RemoteProtocolError("truncated"),
            httpx.Response(204),
        ]
    )
    async with mock_client(send, retries=3, backoff=0.75) as client:
        assert await client.probe({"delay": "3"}) == 204
    assert sleep.await_args_list == [call(0.75), call(1.5), call(2.0)]
    for args in send.await_args_list:
        request = args.args[0]
        assert request.method == "GET"
        assert request.url.params["delay"] == "3"


async def test_failed_calls_open_circuit_and_one_probe_restores_it(monkeypatch):
    """Only exhausted calls count, and exactly one recovery attempt is admitted."""
    now = 0.0
    monkeypatch.setattr(external_client, "monotonic", lambda: now)
    started = asyncio.Event()
    release = asyncio.Event()
    attempts = 0

    async def handler(_request):
        nonlocal attempts
        attempts += 1
        if attempts <= 5:
            raise httpx.ReadTimeout("slow")
        started.set()
        await release.wait()
        return httpx.Response(200)

    async with mock_client(
        handler, retries=1, backoff=0, breaker_threshold=2
    ) as client:
        for expected in ("CLOSED", "OPEN"):
            with pytest.raises(ExternalServiceTimeout):
                await client.probe()
            assert client.breaker.state == expected
        with pytest.raises(ExternalCircuitOpen):
            await client.probe()
        assert attempts == 4

        now = 10.0
        with pytest.raises(ExternalServiceTimeout):
            await client.probe()
        assert attempts == 5
        assert client.breaker.state == "OPEN"

        now = 20.0
        probe = asyncio.create_task(client.probe())
        await asyncio.wait_for(started.wait(), timeout=1)
        assert client.breaker.state == "HALF_OPEN"
        with pytest.raises(ExternalCircuitOpen):
            await client.probe()
        release.set()
        assert await probe == 200
        assert attempts == 6
        assert client.breaker.state == "CLOSED"
        assert await client.probe() == 200


async def test_another_request_can_run_during_backoff(monkeypatch):
    """A delayed retry must not occupy the only available slot."""
    waiting = asyncio.Event()
    resume = asyncio.Event()

    async def pause(_delay):
        waiting.set()
        await resume.wait()

    monkeypatch.setattr(asyncio, "sleep", pause)
    send = AsyncMock(
        side_effect=[httpx.Response(503), httpx.Response(204), httpx.Response(200)]
    )
    async with mock_client(send, max_concurrency=1) as client:
        first = asyncio.create_task(client.probe())
        await asyncio.wait_for(waiting.wait(), timeout=1)
        assert await asyncio.wait_for(client.probe(), timeout=1) == 204
        resume.set()
        assert await first == 200
