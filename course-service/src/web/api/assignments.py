"""FastAPI routes for assignments."""

from uuid import UUID

from fastapi import APIRouter
from pydantic import AwareDatetime

from src.application import assignments as use_cases
from src.schemas.models import (
    Assignment,
    AssignmentCreate,
    AssignmentPatch,
    Assignments,
)
from src.web.api.parameters import ListDep, ResourceId
from src.web.dependencies import IdempotencyDep, UnitOfWorkDep
from src.web.security import CurrentUserDep

course_router = APIRouter(
    prefix="/api/v1/courses",
    tags=["Assignments"],
)

assignment_router = APIRouter(
    prefix="/api/v1/assignments",
    tags=["Assignments"],
)


@course_router.get(
    "/{course_id}/assignments",
    response_model=Assignments,
)
async def get_assignments(
    course_id: UUID,
    unit_of_work: UnitOfWorkDep,
    current_user: CurrentUserDep,
    query: ListDep,
    deadline: AwareDatetime | None = None,
) -> Assignments:
    """Return assignments belonging to a course."""
    return await use_cases.get_assignments(
        course_id, unit_of_work, current_user, query, deadline
    )


@course_router.post(
    "/{course_id}/assignments",
    response_model=Assignment,
    status_code=201,
)
async def create_assignment(
    course_id: UUID,
    body: AssignmentCreate,
    unit_of_work: UnitOfWorkDep,
    current_user: CurrentUserDep,
    idempotency: IdempotencyDep,
) -> Assignment:
    """Create an assignment in a course."""
    return await use_cases.create_assignment(
        course_id, body, unit_of_work, current_user, idempotency
    )


@assignment_router.get("/{id}", response_model=Assignment)
async def get_assignment(
    assignment_id: ResourceId,
    unit_of_work: UnitOfWorkDep,
    current_user: CurrentUserDep,
) -> Assignment:
    """Return an assignment by ID."""
    return await use_cases.get_assignment(assignment_id, unit_of_work, current_user)


@assignment_router.patch("/{id}", response_model=Assignment)
async def patch_assignment(
    assignment_id: ResourceId,
    body: AssignmentPatch,
    unit_of_work: UnitOfWorkDep,
    current_user: CurrentUserDep,
) -> Assignment:
    """Partially update an assignment."""
    return await use_cases.patch_assignment(
        assignment_id, body, unit_of_work, current_user
    )


@assignment_router.delete("/{id}", status_code=204)
async def delete_assignment(
    assignment_id: ResourceId,
    unit_of_work: UnitOfWorkDep,
    current_user: CurrentUserDep,
) -> None:
    """Delete an assignment without dependent submissions."""
    await use_cases.delete_assignment(assignment_id, unit_of_work, current_user)
