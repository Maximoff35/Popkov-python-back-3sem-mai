"""Celery entry point. The broker carries only submission IDs."""

import asyncio
from functools import lru_cache, partial
from typing import Any
from uuid import UUID

from celery import Celery  # type: ignore[import-untyped]
from celery.signals import (  # type: ignore[import-untyped]
    worker_process_shutdown,
    worker_shutdown,
)

from src.application.grading import DeliveryPolicy, process_submission
from src.application.ports import SubmissionAccepted
from src.core.config import get_settings
from src.infrastructure.database.session import make_engine, make_session_factory
from src.infrastructure.database.uow import SqlUnitOfWork
from src.infrastructure.grading import HttpGrader, make_grader_client

settings = get_settings()
celery_app = Celery("course_service", broker=settings.celery_broker_url)
celery_app.conf.update(
    task_default_queue=settings.grading_queue,
    task_serializer="json",
    accept_content=["json"],
    task_ignore_result=True,
    task_acks_late=True,
    task_publish_retry=False,
    worker_prefetch_multiplier=1,
    broker_transport_options={"socket_connect_timeout": 2, "socket_timeout": 3},
)


class GradingRuntime:
    """Share one event loop, HTTP pool and circuit breaker per worker process."""

    def __init__(self) -> None:
        self.runner = asyncio.Runner()
        self.engine = make_engine(settings.database_url)
        self.factory = partial(SqlUnitOfWork, make_session_factory(self.engine))
        self.grader = HttpGrader(make_grader_client(settings, retries=0))
        self.policy = DeliveryPolicy(
            max_retries=settings.grader_retries,
            lease_seconds=max(30, settings.grader_timeout + 10),
            cooldown=settings.grader_breaker_cooldown,
        )

    def grade(self, submission_id: str) -> float | None:
        """Bridge synchronous Celery tasks to the asynchronous use case."""
        return self.runner.run(
            process_submission(
                self.factory,
                self.grader,
                SubmissionAccepted(UUID(submission_id)),
                policy=self.policy,
            )
        )

    def close(self) -> None:
        """Release resources on the same loop that created the connections."""
        try:
            self.runner.run(self.grader.close())
            self.runner.run(self.engine.dispose())
        finally:
            self.runner.close()


@lru_cache(maxsize=1)
def runtime() -> GradingRuntime:
    """Construct resources lazily after Celery starts a worker process."""
    return GradingRuntime()


@worker_shutdown.connect  # type: ignore[untyped-decorator]
@worker_process_shutdown.connect  # type: ignore[untyped-decorator]
def close_worker(**_kwargs: Any) -> None:
    """Handle both solo and prefork worker shutdown."""
    if runtime.cache_info().currsize:
        runtime().close()
        runtime.cache_clear()


@celery_app.task(  # type: ignore[untyped-decorator]
    bind=True, name="courses.grade_submission", max_retries=settings.grader_retries
)
def grade_submission(self: Any, submission_id: str) -> None:
    """Retry temporary failures without blocking the worker during the delay."""
    retry_in = runtime().grade(submission_id)
    if retry_in is not None:
        raise self.retry(countdown=retry_in)
