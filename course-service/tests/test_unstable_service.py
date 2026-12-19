"""Use real HTTP framing to distinguish incomplete bodies from HTTP errors."""

import asyncio
import ssl
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
import uvicorn

from scripts.unstable_service import app
from src.core.external_client import (
    ExternalServiceClient,
    ExternalServiceError,
    ExternalServiceTimeout,
)

pytestmark = pytest.mark.asyncio
Probe = tuple[ExternalServiceClient, uvicorn.Server]
OUTAGES = [{"shutdown": "true"}, {"bet_on_fail": "1"}]


def make_client(port: int, *, retries: int) -> ExternalServiceClient:
    transport = httpx.AsyncHTTPTransport(
        trust_env=False, verify=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    )
    return ExternalServiceClient(
        f"http://127.0.0.1:{port}/",
        timeout=0.5,
        retries=retries,
        backoff=0.01,
        breaker_threshold=5,
        transport=transport,
    )


@pytest_asyncio.fixture
async def probe() -> AsyncIterator[Probe]:
    """Give each test a fresh server on an OS-assigned loopback port."""
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None)
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    try:
        async with asyncio.timeout(5):
            while not server.started:
                await asyncio.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]
        client = make_client(port, retries=1)
        try:
            yield client, server
        finally:
            await client.close()
    finally:
        server.should_exit = True
        await task


async def expect_outage(client: ExternalServiceClient, params: dict[str, str]) -> None:
    with pytest.raises(ExternalServiceError) as error:
        await client.probe(params)
    cause = error.value.__cause__
    assert isinstance(cause, httpx.HTTPStatusError)
    assert cause.response.status_code == 503


async def test_success_and_retry(probe: Probe) -> None:
    client, server = probe
    assert await client.probe() == 200
    await expect_outage(client, {"status_code": "503"})
    assert server.server_state.total_requests == 3  # 200, 503, 503


async def test_local_grader_works_with_an_unreachable_proxy(
    probe: Probe, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Use the production transport even when a global proxy is configured."""
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    client = ExternalServiceClient(probe[0].url, retries=0)
    try:
        assert await client.probe() == 200
    finally:
        await client.close()


async def test_delay_exceeds_timeout(probe: Probe) -> None:
    client, _ = probe
    with pytest.raises(ExternalServiceTimeout):
        await client.probe({"delay": "0.8"})


@pytest.mark.parametrize("flag", ["broken_content", "broken_stream"])
async def test_incomplete_response(probe: Probe, flag: str) -> None:
    client, _ = probe
    with pytest.raises(ExternalServiceError) as error:
        await client.probe({flag: "true"})
    assert isinstance(error.value.__cause__, httpx.RemoteProtocolError)


@pytest.mark.parametrize("params", OUTAGES)
async def test_outage_is_local_to_request(probe: Probe, params: dict[str, str]) -> None:
    client, _ = probe
    await expect_outage(client, params)
    assert await client.probe() == 200


@pytest.mark.parametrize("params", OUTAGES)
async def test_outage_stops_disposable_server(params: dict[str, str]) -> None:
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        "-B",
        "-m",
        "scripts.unstable_service",
        "--test-child",
        cwd=Path(__file__).resolve().parents[1],
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        assert child.stdout is not None
        port = int(await asyncio.wait_for(child.stdout.readline(), timeout=10))
        client = make_client(port, retries=0)
        try:
            assert await client.probe() == 200
            await expect_outage(client, params)
            assert await asyncio.wait_for(child.wait(), timeout=5) == 0
        finally:
            await client.close()
    finally:
        if child.returncode is None:  # Cleanup only if the test failed.
            child.terminate()
            await child.wait()
