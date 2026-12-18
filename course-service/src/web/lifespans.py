"""Application lifespan handlers."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI

from src.core.config import get_settings
from src.core.external_client import ExternalServiceClient
from src.infrastructure.grading import HttpGrader, OutboxWorker
from src.infrastructure.memory import MemoryState, MemoryStorage
from src.schemas.models import User, UserRole

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan_service_router(_app: FastAPI) -> AsyncIterator[None]:
    """Handle service router startup and shutdown."""
    logger.debug("Lifespan (service router) startup")
    yield
    logger.debug("Lifespan (service router) shutdown")


@asynccontextmanager
async def lifespan_app(_app: FastAPI) -> AsyncIterator[None]:
    """Initialize and close application resources."""

    logger.debug("Lifespan (app) startup")
    settings = get_settings()
    initial_state = MemoryState()
    if settings.dev_bootstrap_admin:
        initial_state.users[1] = User(
            id=1,
            full_name="Development Administrator",
            email="admin@example.com",
            role=UserRole.ADMIN,
            created_at=datetime.now(timezone.utc),
        )
        initial_state.next_user_id = 2
    storage = MemoryStorage(initial_state)
    grader = ExternalServiceClient(
        url=settings.grader_url,
        timeout=settings.grader_timeout,
        max_concurrency=settings.grader_max_concurrency,
    )
    adapter = HttpGrader(grader)
    worker = OutboxWorker(storage.transaction, adapter, settings.grader_max_concurrency)
    _app.state.unit_of_work = storage.transaction
    _app.state.grader = grader
    _app.state.outbox_worker = worker
    stop = asyncio.Event()
    worker_task = asyncio.create_task(worker.run(stop))
    try:
        yield
    finally:
        stop.set()
        try:
            await worker_task
        finally:
            await adapter.close()
            logger.debug("Lifespan (app) shutdown")
