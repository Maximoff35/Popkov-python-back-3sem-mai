"""Loopback HTTP failure simulator for lab 6. Run with uvicorn on 127.0.0.1."""

import asyncio
import random
import sys
from collections.abc import AsyncIterator

import uvicorn
from fastapi import FastAPI, Query, Response
from fastapi.responses import StreamingResponse

app = FastAPI(title="Unstable service")


async def broken_body(delay: float) -> AsyncIterator[bytes]:
    """Interrupt a chunked response after the client receives some data."""
    yield b"1" * 1000
    yield b"2" * 1000
    await asyncio.sleep(delay)
    raise ConnectionResetError("Simulated interruption")


@app.get("/")
async def probe(
    status_code: int = Query(200, ge=200, le=599),
    delay: float = Query(0, ge=0, le=60),
    bet_on_fail: float = Query(0, ge=0, le=1),
    broken_content: bool = False,
    broken_stream: bool = False,
    shutdown: bool = False,
) -> Response:
    """Only the disposable test process stops on an outage."""
    if broken_stream:
        return StreamingResponse(broken_body(delay), status_code=status_code)
    await asyncio.sleep(delay)
    if shutdown or random.random() < bet_on_fail:
        if server := getattr(app.state, "test_server", None):
            server.should_exit = True
        return Response(status_code=503, headers={"Connection": "close"})
    if broken_content:
        # Announce one byte but end the response without sending it.
        return Response(status_code=status_code, headers={"Content-Length": "1"})
    return Response(status_code=status_code)


async def run_test_server() -> None:
    """Tell the parent the port only after Uvicorn is ready to serve requests."""
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning")
    )
    app.state.test_server = server
    task = asyncio.create_task(server.serve())
    while not server.started and not task.done():
        await asyncio.sleep(0.01)
    if server.started:
        print(server.servers[0].sockets[0].getsockname()[1], flush=True)
    await task


if __name__ == "__main__" and sys.argv[1:] == ["--test-child"]:
    asyncio.run(run_test_server())
