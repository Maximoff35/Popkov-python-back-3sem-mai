"""FastAPI routes for submissions."""

from fastapi import APIRouter

from src.application import submissions as use_cases
from src.schemas.models import (
    Submission,
    SubmissionCreate,
    Submissions,
    SubmissionStatus,
)
from src.web.api.parameters import ListDep, ResourceId
from src.web.dependencies import IdempotencyDep, UnitOfWorkDep
from src.web.security import CurrentUserDep

assignment_router = APIRouter(
    prefix="/api/v1/assignments",
    tags=["Submissions"],
)

submission_router = APIRouter(
    prefix="/api/v1/submissions",
    tags=["Submissions"],
)


@assignment_router.get(
    "/{id}/submissions",
    response_model=Submissions,
)
async def get_submissions(
    assignment_id: ResourceId,
    unit_of_work: UnitOfWorkDep,
    current_user: CurrentUserDep,
    query: ListDep,
    status: SubmissionStatus | None = None,
) -> Submissions:
    """Return submissions for an assignment."""
    return await use_cases.get_submissions(
        assignment_id, unit_of_work, current_user, query, status
    )


@assignment_router.post(
    "/{id}/submissions",
    response_model=Submission,
    status_code=201,
)
# The request and background task queue are separate FastAPI inputs.
# pylint: disable-next=too-many-arguments,too-many-positional-arguments
async def create_submission(
    assignment_id: ResourceId,
    body: SubmissionCreate,
    unit_of_work: UnitOfWorkDep,
    current_user: CurrentUserDep,
    idempotency: IdempotencyDep,
) -> Submission:
    """Submit an assignment solution."""
    return await use_cases.create_submission(
        assignment_id, body, unit_of_work, current_user, idempotency
    )


@submission_router.get(
    "/{id}",
    response_model=Submission,
)
async def get_submission(
    submission_id: ResourceId,
    unit_of_work: UnitOfWorkDep,
    current_user: CurrentUserDep,
) -> Submission:
    """Return a submission by ID."""
    return await use_cases.get_submission(submission_id, unit_of_work, current_user)
