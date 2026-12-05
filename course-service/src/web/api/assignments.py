"""Assignment API endpoints."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException
from pydantic import AwareDatetime

from src.core.idempotency import IdempotencyDep, get_idempotent, save_idempotent
from src.core.security import CurrentUserDep
from src.core.storage import MemoryStorage, StorageDep
from src.schemas.models import (
    Assignment,
    AssignmentCreate,
    AssignmentPatch,
    Assignments,
)
from src.web.api.courses import (
    _get_course,
    _require_course_access,
    _require_course_professor,
)
from src.web.api.parameters import ListDep, ResourceId, paginate

course_router = APIRouter(
    prefix="/api/v1/courses",
    tags=["Assignments"],
)

assignment_router = APIRouter(
    prefix="/api/v1/assignments",
    tags=["Assignments"],
)


def get_assignment_or_404(storage: MemoryStorage, assignment_id: UUID) -> Assignment:
    """Look up an assignment or raise the API's missing-resource error."""
    assignment = storage.assignments.get(assignment_id)
    if assignment is None:
        raise HTTPException(404, "Assignment not found")
    return assignment


@course_router.get(
    "/{course_id}/assignments",
    response_model=Assignments,
)
async def get_assignments(
    course_id: UUID,
    storage: StorageDep,
    current_user: CurrentUserDep,
    query: ListDep,
    deadline: AwareDatetime | None = None,
) -> Assignments:
    """Return assignments belonging to a course."""

    async with storage.lock:
        course = _get_course(storage, course_id)
        _require_course_access(storage, course, current_user)

        assignments = [
            assignment
            for assignment in storage.assignments.values()
            if assignment.course_id == course_id
        ]

    if deadline is not None:
        assignments = [
            assignment
            for assignment in assignments
            if assignment.deadline is not None and assignment.deadline <= deadline
        ]

    assignments.sort(key=lambda assignment: assignment.id)
    if query.sort is not None:
        field, direction = query.sort.split(":")

        allowed = {
            "title",
            "deadline",
            "created_at",
            "updated_at",
        }

        if field not in allowed:
            raise HTTPException(422, "Unsupported sort field")

        assignments.sort(
            key=lambda assignment: (
                getattr(assignment, field) is None,
                getattr(assignment, field),
            ),
            reverse=direction == "desc",
        )
    else:
        assignments.sort(
            key=lambda assignment: assignment.created_at,
            reverse=True,
        )

    data, pagination = paginate(assignments, query)
    return Assignments(data=data, pagination=pagination)


@course_router.post(
    "/{course_id}/assignments",
    response_model=Assignment,
    status_code=201,
)
async def create_assignment(
    course_id: UUID,
    body: AssignmentCreate,
    storage: StorageDep,
    current_user: CurrentUserDep,
    idempotency: IdempotencyDep,
) -> Assignment:
    """Create an assignment in a course."""

    async with storage.lock:
        cached = get_idempotent(storage, idempotency, current_user.id, body, Assignment)
        if cached is not None:
            return cached

        course = _get_course(storage, course_id)
        _require_course_professor(course, current_user)

        now = datetime.now(timezone.utc)

        assignment = Assignment(
            id=uuid4(),
            course_id=course_id,
            title=body.title,
            description=body.description,
            deadline=body.deadline,
            created_at=now,
            updated_at=now,
        )

        storage.assignments[assignment.id] = assignment

        save_idempotent(storage, idempotency, current_user.id, body, assignment)

        return assignment


@assignment_router.get("/{id}", response_model=Assignment)
async def get_assignment(
    assignment_id: ResourceId,
    storage: StorageDep,
    current_user: CurrentUserDep,
) -> Assignment:
    """Return an assignment by ID."""

    async with storage.lock:
        assignment = get_assignment_or_404(storage, assignment_id)

        course = _get_course(storage, assignment.course_id)
        _require_course_access(storage, course, current_user)

        return assignment


@assignment_router.patch("/{id}", response_model=Assignment)
async def patch_assignment(
    assignment_id: ResourceId,
    body: AssignmentPatch,
    storage: StorageDep,
    current_user: CurrentUserDep,
) -> Assignment:
    """Partially update an assignment."""

    changes = body.model_dump(exclude_unset=True)

    if not changes:
        raise HTTPException(422, "Empty update")

    # Deadline may be explicitly set to null.
    if any(value is None and field != "deadline" for field, value in changes.items()):
        raise HTTPException(422, "Invalid update")

    async with storage.lock:
        assignment = get_assignment_or_404(storage, assignment_id)

        course = _get_course(storage, assignment.course_id)
        _require_course_professor(course, current_user)

        updated = assignment.model_copy(
            update={
                **changes,
                "updated_at": datetime.now(timezone.utc),
            }
        )

        storage.assignments[assignment_id] = updated

        return updated


@assignment_router.delete("/{id}", status_code=204)
async def delete_assignment(
    assignment_id: ResourceId,
    storage: StorageDep,
    current_user: CurrentUserDep,
) -> None:
    """Delete an assignment without dependent submissions."""

    async with storage.lock:
        assignment = get_assignment_or_404(storage, assignment_id)

        course = _get_course(storage, assignment.course_id)
        _require_course_professor(course, current_user)

        has_submissions = any(
            submission.assignment_id == assignment_id
            for submission in storage.submissions.values()
        )

        if has_submissions:
            raise HTTPException(
                409,
                "Cannot delete an assignment with submissions",
            )

        del storage.assignments[assignment_id]
