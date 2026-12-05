
"""Experiment with asynchronous HTTP concurrency limits."""

import asyncio
from time import perf_counter

import httpx

from src.core.external_client import ExternalServiceClient

REQUEST_COUNT = 6


async def experiment(limit: int, delay: float) -> None:
    active = 0
    peak_active = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal active, peak_active

        active += 1
        peak_active = max(peak_active, active)

        try:
            await asyncio.sleep(delay)
            return httpx.Response(200, json={"score": 90})
        finally:
            active -= 1

    client = ExternalServiceClient(
        url="http://127.0.0.1:8899/grade",
        timeout=5.0,
        max_concurrency=limit,
        transport=httpx.MockTransport(handler),
    )

    try:
        start = perf_counter()

        results = await asyncio.gather(
            *(
                client.evaluate(f"Solution {i}")
                for i in range(REQUEST_COUNT)
            )
        )

        elapsed = perf_counter() - start
    finally:
        await client.close()

    assert results == [90] * REQUEST_COUNT
    assert peak_active <= limit

    print(
        f"Delay: {delay:.1f} s, "
        f"Limit: {limit}, "
        f"Requests: {REQUEST_COUNT}, "
        f"Peak concurrency: {peak_active}, "
        f"Elapsed: {elapsed:.3f} s"
    )


async def main() -> None:
    for delay in (0.1, 0.2):
        for limit in (1, 2, 3):
            await experiment(limit, delay)


if __name__ == "__main__":
    asyncio.run(main())
