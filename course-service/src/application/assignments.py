"""Business rules for assignments use cases."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

from pydantic import AwareDatetime

from src.application.access import (
    find_assignment,
    find_course,
    find_visible_assignment,
    require_course_access,
    require_course_professor,
)
from src.application.errors import Conflict, InvalidInput
from src.application.idempotency import (
    IdempotencyRequest,
    get_idempotent,
    save_idempotent,
)
from src.application.ports import UnitOfWorkFactory
from src.application.queries import ListParameters, paginate
from src.schemas.models import (
    Assignment,
    AssignmentCreate,
    AssignmentPatch,
    Assignments,
    User,
)


async def get_assignments(
    course_id: UUID,
    unit_of_work: UnitOfWorkFactory,
    current_user: User,
    query: ListParameters,
    deadline: AwareDatetime | None = None,
) -> Assignments:
    """Return assignments belonging to a course."""

    async with unit_of_work() as transaction:
        repositories = transaction.repositories
        course = await find_course(repositories, course_id)
        await require_course_access(repositories, course, current_user)

        assignments = [
            assignment
            for assignment in await repositories.assignments.list()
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
            raise InvalidInput("Unsupported sort field")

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


async def create_assignment(
    course_id: UUID,
    body: AssignmentCreate,
    unit_of_work: UnitOfWorkFactory,
    current_user: User,
    idempotency: IdempotencyRequest,
) -> Assignment:
    """Create an assignment in a course."""

    async with unit_of_work(write=True) as transaction:
        repositories = transaction.repositories
        course = await find_course(repositories, course_id)
        require_course_professor(course, current_user)

        cached = await get_idempotent(
            repositories.idempotency, idempotency, current_user.id, body, Assignment
        )
        if cached is not None:
            return cached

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

        await repositories.assignments.put(assignment.id, assignment)

        await save_idempotent(
            repositories.idempotency, idempotency, current_user.id, body, assignment
        )

        await transaction.commit()
        return assignment


async def get_assignment(
    assignment_id: UUID,
    unit_of_work: UnitOfWorkFactory,
    current_user: User,
) -> Assignment:
    """Return an assignment by ID."""

    async with unit_of_work() as transaction:
        return await find_visible_assignment(
            transaction.repositories, assignment_id, current_user
        )


async def patch_assignment(
    assignment_id: UUID,
    body: AssignmentPatch,
    unit_of_work: UnitOfWorkFactory,
    current_user: User,
) -> Assignment:
    """Partially update an assignment."""

    changes = body.model_dump(exclude_unset=True)

    if not changes:
        raise InvalidInput("Empty update")

    # Deadline may be explicitly set to null.
    if any(value is None and field != "deadline" for field, value in changes.items()):
        raise InvalidInput("Invalid update")

    async with unit_of_work(write=True) as transaction:
        repositories = transaction.repositories
        assignment = await find_assignment(repositories, assignment_id)

        course = await find_course(repositories, assignment.course_id)
        require_course_professor(course, current_user)

        updated = assignment.model_copy(
            update={
                **changes,
                "updated_at": datetime.now(timezone.utc),
            }
        )

        await repositories.assignments.put(assignment_id, updated)

        await transaction.commit()
        return updated


async def delete_assignment(
    assignment_id: UUID,
    unit_of_work: UnitOfWorkFactory,
    current_user: User,
) -> None:
    """Delete an assignment without dependent submissions."""

    async with unit_of_work(write=True) as transaction:
        repositories = transaction.repositories
        assignment = await find_assignment(repositories, assignment_id)

        course = await find_course(repositories, assignment.course_id)
        require_course_professor(course, current_user)

        has_submissions = bool(
            await repositories.submissions.for_assignment(assignment_id)
        )

        if has_submissions:
            raise Conflict("Cannot delete an assignment with submissions")

        await repositories.assignments.discard(assignment_id)
        await transaction.commit()
