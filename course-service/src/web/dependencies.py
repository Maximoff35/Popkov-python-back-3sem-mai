"""FastAPI bindings for use-case dependencies and idempotency input."""

from typing import Annotated, cast
from uuid import UUID

from fastapi import Depends, Header, Request
from pydantic import TypeAdapter, ValidationError

from src.application.idempotency import IdempotencyRequest
from src.application.ports import CourseCache, UnitOfWorkFactory
from src.infrastructure.rate_limit import RedisSubmissionLimiter

_STUDENT_ID = TypeAdapter(int)
_RESOURCE_ID = TypeAdapter(UUID)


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
    """Keep the original URI format but normalize equivalent path IDs."""
    params = request.path_params.copy()
    for name, value in params.items():
        adapter = _STUDENT_ID if name == "student_id" else _RESOURCE_ID
        try:
            params[name] = adapter.validate_python(value)
        except ValidationError:
            # Let FastAPI report invalid path parameters as usual.
            continue
    scope = request.scope["route"].path_format.format(**params)
    return IdempotencyRequest(scope, key)


SubmissionLimiterDep = Annotated[
    RedisSubmissionLimiter, Depends(get_submission_limiter)
]
CourseCacheDep = Annotated[CourseCache, Depends(get_course_cache)]
UnitOfWorkDep = Annotated[UnitOfWorkFactory, Depends(get_unit_of_work_factory)]
IdempotencyDep = Annotated[IdempotencyRequest, Depends(get_idempotency_request)]
