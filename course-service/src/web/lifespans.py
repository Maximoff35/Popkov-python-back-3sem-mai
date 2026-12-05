"""Application lifespan handlers."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI

from src.core.config import get_settings
from src.core.external_client import ExternalServiceClient
from src.core.storage import MemoryStorage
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
    storage = MemoryStorage()
    if settings.dev_bootstrap_admin:
        storage.users[1] = User(
            id=1,
            full_name="Development Administrator",
            email="admin@example.com",
            role=UserRole.ADMIN,
            created_at=datetime.now(timezone.utc),
        )
        storage.next_user_id = 2
    grader = ExternalServiceClient(
        url=settings.grader_url,
        timeout=settings.grader_timeout,
        max_concurrency=settings.grader_max_concurrency,
    )
    _app.state.storage = storage
    _app.state.grader = grader
    try:
        yield
    finally:
        await grader.close()
        logger.debug("Lifespan (app) shutdown")
