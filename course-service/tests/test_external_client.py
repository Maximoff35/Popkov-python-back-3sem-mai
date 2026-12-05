
"""Tests for the asynchronous external service client."""

import asyncio

import httpx
import pytest

from src.core.external_client import (
    ExternalServiceClient,
    ExternalServiceError,
    ExternalServiceTimeout,
)

URL = "http://127.0.0.1:8899/grade"


def test_external_service_success():
    async def scenario():
        async def handler(request):
            assert request.method == "POST"
            assert request.url.path == "/grade"

            return httpx.Response(
                200,
                json={"score": 87},
            )

        client = ExternalServiceClient(
            url=URL,
            transport=httpx.MockTransport(handler),
        )

        try:
            result = await client.evaluate("Student solution")
            assert result == 87
        finally:
            await client.close()

    asyncio.run(scenario())


def test_external_service_timeout():
    async def scenario():
        async def handler(request):
            await asyncio.sleep(0.1)
            return httpx.Response(200, json={"score": 90})

        client = ExternalServiceClient(
            url=URL,
            timeout=0.02,
            transport=httpx.MockTransport(handler),
        )

        try:
            with pytest.raises(ExternalServiceTimeout):
                await client.evaluate("Student solution")
        finally:
            await client.close()

    asyncio.run(scenario())


def test_external_service_http_error():
    async def scenario():
        async def handler(request):
            return httpx.Response(503)

        client = ExternalServiceClient(
            url=URL,
            transport=httpx.MockTransport(handler),
        )

        try:
            with pytest.raises(ExternalServiceError):
                await client.evaluate("Student solution")
        finally:
            await client.close()

    asyncio.run(scenario())


def test_external_service_concurrency():
    async def scenario():
        active = 0
        maximum_active = 0

        async def handler(request):
            nonlocal active, maximum_active

            active += 1
            maximum_active = max(maximum_active, active)

            try:
                await asyncio.sleep(0.03)
                return httpx.Response(200, json={"score": 75})
            finally:
                active -= 1

        client = ExternalServiceClient(
            url=URL,
            timeout=2.0,
            max_concurrency=2,
            transport=httpx.MockTransport(handler),
        )

        try:
            results = await asyncio.gather(
                *(client.evaluate(f"Solution {i}") for i in range(10))
            )
        finally:
            await client.close()

        assert results == [75] * 10

        # No more than two requests at the same time.
        assert maximum_active == 2

    asyncio.run(scenario())
