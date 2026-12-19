"""Reused access rules and resource lookups for the use cases."""

from uuid import UUID

from src.application.errors import AccessDenied, InvalidInput, ResourceNotFound
from src.application.ports import Repositories
from src.schemas.models import Assignment, Course, Submission, User, UserRole


def require_admin(user: User) -> None:
    """Reserve administrative operations for administrators."""
    if user.role != UserRole.ADMIN:
        raise AccessDenied("Administrator permissions required")


async def find_course(repositories: Repositories, course_id: UUID) -> Course:
    """Load a course or report a missing resource."""
    course = await repositories.courses.get(course_id)
    if course is None:
        raise ResourceNotFound("Course not found")
    return course


async def find_assignment(
    repositories: Repositories, assignment_id: UUID
) -> Assignment:
    """Load an assignment or report a missing resource."""
    assignment = await repositories.assignments.get(assignment_id)
    if assignment is None:
        raise ResourceNotFound("Assignment not found")
    return assignment


async def find_visible_assignment(
    repositories: Repositories, assignment_id: UUID, user: User
) -> Assignment:
    """Find an assignment and enforce its course's visibility."""
    assignment = await find_assignment(repositories, assignment_id)
    course = await find_course(repositories, assignment.course_id)
    await require_course_access(repositories, course, user)
    return assignment


async def find_submission_context(
    repositories: Repositories, submission_id: UUID
) -> tuple[Submission, Course]:
    """Load a submission and the course that governs access to it."""
    submission = await repositories.submissions.get(submission_id)
    if submission is None:
        raise ResourceNotFound("Submission not found")
    assignment = await find_assignment(repositories, submission.assignment_id)
    return submission, await find_course(repositories, assignment.course_id)


async def can_view_course(
    repositories: Repositories,
    course: Course,
    user: User,
    enrolled_course_ids: frozenset[UUID] | None = None,
) -> bool:
    """Check role, professor assignment or course enrollment."""
    if user.role == UserRole.ADMIN:
        return True
    if user.role == UserRole.PROFESSOR:
        return course.professor_id == user.id
    if enrolled_course_ids is not None:
        return course.id in enrolled_course_ids
    return user.id in await repositories.enrollments.members(course.id)


async def require_course_access(
    repositories: Repositories, course: Course, user: User
) -> None:
    """Reject a request when the actor cannot view the course."""
    if not await can_view_course(repositories, course, user):
        raise AccessDenied("Access denied")


def require_course_professor(course: Course, user: User) -> None:
    """Restrict instructor operations to the assigned professor."""
    if user.role != UserRole.PROFESSOR or course.professor_id != user.id:
        raise AccessDenied("Only the assigned professor can modify this course")


async def validate_professor(repositories: Repositories, professor_id: int) -> None:
    """Check that the selected user exists and has the instructor role."""
    professor = await repositories.users.get(professor_id)
    if professor is None:
        raise ResourceNotFound("Professor not found")
    if professor.role != UserRole.PROFESSOR:
        raise InvalidInput("The selected user is not a professor")


def require_student_submission_access(submission: Submission, user: User) -> None:
    """Prevent students from reading another student's submission or review."""
    if user.role == UserRole.STUDENT and submission.student_id != user.id:
        raise AccessDenied("Access denied")
