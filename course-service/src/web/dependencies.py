"""FastAPI bindings for use-case dependencies and idempotency input."""

from typing import Annotated, cast
from uuid import UUID

from fastapi import Depends, Header, Request

from src.application.idempotency import IdempotencyRequest
from src.application.ports import CourseCache, UnitOfWorkFactory
from src.infrastructure.rate_limit import RedisSubmissionLimiter


def get_unit_of_work_factory(request: Request) -> UnitOfWorkFactory:
    """Read the factory configured during application startup."""
    return cast(UnitOfWorkFactory, request.app.state.unit_of_work)


def get_course_cache(request: Request) -> CourseCache:
    """Share the Redis connection pool across requests."""
    return cast(CourseCache, request.app.state.course_cache)


def get_submission_limiter(request: Request) -> RedisSubmissionLimiter:
    """Get the shared counter for POST submission requests."""
    return cast(RedisSubmissionLimiter, request.app.state.submission_limiter)


def get_idempotency_request(
    request: Request, key: Annotated[UUID, Header(alias="Idempotency-Key")]
) -> IdempotencyRequest:
    """Read the operation scope and the required request header."""
    return IdempotencyRequest(request.url.path, key)


SubmissionLimiterDep = Annotated[
    RedisSubmissionLimiter, Depends(get_submission_limiter)
]
CourseCacheDep = Annotated[CourseCache, Depends(get_course_cache)]
UnitOfWorkDep = Annotated[UnitOfWorkFactory, Depends(get_unit_of_work_factory)]
IdempotencyDep = Annotated[IdempotencyRequest, Depends(get_idempotency_request)]
