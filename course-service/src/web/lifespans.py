"""Application lifespan handlers."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI
from sqlalchemy import Connection, inspect

from src.application.ports import UnitOfWorkFactory
from src.core.config import get_settings
from src.infrastructure.course_cache import RedisCourseCache, make_redis
from src.infrastructure.database.models import Base
from src.infrastructure.database.session import make_engine, make_session_factory
from src.infrastructure.database.uow import SqlUnitOfWork
from src.infrastructure.grading import HttpGrader, OutboxWorker, make_grader_client
from src.infrastructure.outbox_publisher import OutboxPublisher
from src.infrastructure.rate_limit import RedisSubmissionLimiter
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
        if existing is not None and existing.role == UserRole.ADMIN:
            return
        # Another administrator may have taken over after the first launch.
        if any(user.role == UserRole.ADMIN for user in await users.list()):
            return
        if existing is not None:
            raise RuntimeError("Cannot bootstrap admin: ID 1 is already occupied")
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


def _check_schema(connection: Connection) -> None:
    """Reject outdated tables before starting the API and its background tasks."""
    inspector = inspect(connection)
    tables = set(inspector.get_table_names())
    for table in Base.metadata.tables.values():
        if table.name not in tables:
            raise RuntimeError(
                f"Missing table {table.name}. Run: uv run alembic upgrade head"
            )
        columns = {col["name"] for col in inspector.get_columns(table.name)}
        missing = sorted(set(table.columns.keys()) - columns)
        if missing:
            raise RuntimeError(
                f"Missing columns in {table.name}: {', '.join(missing)}. "
                "Run: uv run alembic upgrade head"
            )


@asynccontextmanager
async def lifespan_app(_app: FastAPI) -> AsyncIterator[None]:
    """Share the engine between requests and the worker, never their sessions."""
    settings = get_settings()
    async with AsyncExitStack() as resources:
        engine = make_engine(settings.database_url)
        resources.push_async_callback(engine.dispose)
        async with engine.connect() as connection:
            await connection.run_sync(_check_schema)

        redis = make_redis(settings.redis_url)
        resources.push_async_callback(redis.aclose)
        _app.state.course_cache = RedisCourseCache(
            redis, settings.course_cache_ttl, enabled=settings.cache_enabled
        )
        _app.state.submission_limiter = RedisSubmissionLimiter(
            redis,
            settings.submission_rate_limit,
            settings.submission_window_seconds,
            enabled=settings.rate_limit_enabled,
        )
        sessions = make_session_factory(engine)

        def unit_of_work(*, write: bool = False) -> SqlUnitOfWork:
            return SqlUnitOfWork(sessions, write=write)

        if settings.dev_bootstrap_admin:
            await _bootstrap_admin(unit_of_work)

        _app.state.unit_of_work = unit_of_work
        worker: OutboxWorker | OutboxPublisher
        if settings.grading_backend == "celery":
            # Importing this module builds the Celery app from the current settings.
            # pylint: disable-next=import-outside-toplevel
            from src.infrastructure.celery_tasks import grade_submission

            worker = OutboxPublisher(unit_of_work, grade_submission.delay)
        else:
            grader = make_grader_client(settings, retries=settings.grader_retries)
            adapter = HttpGrader(grader)
            resources.push_async_callback(adapter.close)
            worker = OutboxWorker(
                unit_of_work,
                adapter,
                settings.grader_max_concurrency,
                cooldown=settings.grader_breaker_cooldown,
            )
            _app.state.grader = grader
        _app.state.outbox_worker = worker
        stop = asyncio.Event()
        worker_task = asyncio.create_task(worker.run(stop))
        try:
            yield
        finally:
            stop.set()
            await worker_task
