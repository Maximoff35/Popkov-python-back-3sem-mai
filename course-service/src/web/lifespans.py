"""Application lifespan handlers."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI
from sqlalchemy import inspect

from src.application.ports import UnitOfWorkFactory
from src.core.config import get_settings
from src.core.external_client import ExternalServiceClient
from src.infrastructure.database.models import Base
from src.infrastructure.database.session import make_engine, make_session_factory
from src.infrastructure.database.uow import SqlUnitOfWork
from src.infrastructure.grading import HttpGrader, OutboxWorker
from src.schemas.models import User, UserRole

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan_service_router(_app: FastAPI) -> AsyncIterator[None]:
    """Handle service router startup and shutdown."""
    logger.debug("Lifespan (service router) startup")
    yield
    logger.debug("Lifespan (service router) shutdown")


async def _bootstrap_admin(factory: UnitOfWorkFactory) -> None:
    """Reserve ID 1 once without resetting an existing database."""
    async with factory(write=True) as transaction:
        users = transaction.repositories.users
        existing = await users.get(1)
        if existing is not None:
            if existing.role != UserRole.ADMIN:
                raise RuntimeError("Cannot bootstrap admin: ID 1 is already occupied")
            return
        if await users.next_id() != 1:
            raise RuntimeError("Admin bootstrap requires a new database")
        admin = User(
            id=1,
            full_name="Development Administrator",
            email="admin@example.com",
            role=UserRole.ADMIN,
            created_at=datetime.now(timezone.utc),
        )
        await users.put(admin.id, admin)
        await transaction.commit()


@asynccontextmanager
async def lifespan_app(_app: FastAPI) -> AsyncIterator[None]:
    """Share the engine between requests and the worker, never their sessions."""
    settings = get_settings()
    async with AsyncExitStack() as resources:
        engine = make_engine(settings.database_url)
        resources.push_async_callback(engine.dispose)
        async with engine.connect() as connection:
            tables = await connection.run_sync(
                lambda conn: inspect(conn).get_table_names()
            )
        if not set(Base.metadata.tables).issubset(tables):
            raise RuntimeError(
                "Missing database tables. Run: uv run alembic upgrade head"
            )

        sessions = make_session_factory(engine)

        def unit_of_work(*, write: bool = False) -> SqlUnitOfWork:
            return SqlUnitOfWork(sessions, write=write)

        if settings.dev_bootstrap_admin:
            await _bootstrap_admin(unit_of_work)

        grader = ExternalServiceClient(
            url=settings.grader_url,
            timeout=settings.grader_timeout,
            max_concurrency=settings.grader_max_concurrency,
            retries=settings.grader_retries,
            backoff=settings.grader_backoff,
            breaker_threshold=settings.grader_breaker_threshold,
            breaker_cooldown=settings.grader_breaker_cooldown,
        )
        adapter = HttpGrader(grader)
        resources.push_async_callback(adapter.close)
        worker = OutboxWorker(
            unit_of_work,
            adapter,
            settings.grader_max_concurrency,
            cooldown=settings.grader_breaker_cooldown,
        )
        _app.state.unit_of_work = unit_of_work
        _app.state.grader = grader
        _app.state.outbox_worker = worker
        stop = asyncio.Event()
        worker_task = asyncio.create_task(worker.run(stop))
        try:
            yield
        finally:
            stop.set()
            await worker_task
