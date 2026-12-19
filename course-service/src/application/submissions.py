"""Business rules for submissions use cases."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

from src.application.access import (
    find_assignment,
    find_course,
    find_submission_context,
    find_visible_assignment,
    require_course_access,
    require_student_submission_access,
)
from src.application.errors import AccessDenied, Conflict, InvalidInput
from src.application.idempotency import (
    IdempotencyRequest,
    get_idempotent,
    save_idempotent,
)
from src.application.ports import SubmissionAccepted, UnitOfWorkFactory
from src.application.queries import ListParameters, paginate
from src.schemas.models import (
    Submission,
    SubmissionCreate,
    Submissions,
    SubmissionStatus,
    User,
    UserRole,
)


async def get_submissions(
    assignment_id: UUID,
    unit_of_work: UnitOfWorkFactory,
    current_user: User,
    query: ListParameters,
    status: SubmissionStatus | None = None,
) -> Submissions:
    """Return submissions for an assignment."""

    async with unit_of_work() as transaction:
        repositories = transaction.repositories
        await find_visible_assignment(repositories, assignment_id, current_user)
        submissions = await repositories.submissions.for_assignment(assignment_id)

    # Students can see only their own submissions.
    if current_user.role == UserRole.STUDENT:
        submissions = [
            submission
            for submission in submissions
            if submission.student_id == current_user.id
        ]

    if status is not None:
        submissions = [
            submission for submission in submissions if submission.status == status
        ]

    submissions.sort(key=lambda submission: submission.id)
    if query.sort is not None:
        field, direction = query.sort.split(":")

        allowed = {
            "submitted_at",
            "attempt_number",
            "student_id",
            "status",
        }

        if field not in allowed:
            raise InvalidInput("Unsupported sort field")

        submissions.sort(
            key=lambda submission: getattr(submission, field),
            reverse=direction == "desc",
        )
    else:
        submissions.sort(
            key=lambda submission: submission.submitted_at,
            reverse=True,
        )

    data, pagination = paginate(submissions, query)
    return Submissions(data=data, pagination=pagination)


async def create_submission(
    assignment_id: UUID,
    body: SubmissionCreate,
    unit_of_work: UnitOfWorkFactory,
    current_user: User,
    idempotency: IdempotencyRequest,
) -> Submission:
    """Submit an assignment solution."""

    if current_user.role != UserRole.STUDENT:
        raise AccessDenied("Only students can submit assignments")

    async with unit_of_work(write=True) as transaction:
        repositories = transaction.repositories
        assignment = await find_assignment(repositories, assignment_id)

        course = await find_course(repositories, assignment.course_id)

        students = await repositories.enrollments.members(course.id)

        if current_user.id not in students:
            raise AccessDenied("Student is not enrolled in this course")

        cached = await get_idempotent(
            repositories.idempotency, idempotency, current_user.id, body, Submission
        )
        if cached is not None:
            return cached

        previous_attempts = await repositories.submissions.count_attempts(
            assignment_id, current_user.id
        )

        if previous_attempts >= 3:
            raise Conflict(
                "Maximum number of attempts reached", code="SUBMISSION_LIMIT_EXCEEDED"
            )

        submission = Submission(
            id=uuid4(),
            assignment_id=assignment_id,
            student_id=current_user.id,
            attempt_number=previous_attempts + 1,
            content=body.content,
            status=SubmissionStatus.SUBMITTED,
            submitted_at=datetime.now(timezone.utc),
        )

        await repositories.submissions.put(submission.id, submission)

        await save_idempotent(
            repositories.idempotency, idempotency, current_user.id, body, submission
        )
        await repositories.outbox.put(submission.id, SubmissionAccepted(submission.id))
        await transaction.commit()
        return submission


async def get_submission(
    submission_id: UUID,
    unit_of_work: UnitOfWorkFactory,
    current_user: User,
) -> Submission:
    """Return a submission by ID."""

    async with unit_of_work() as transaction:
        repositories = transaction.repositories
        submission, course = await find_submission_context(repositories, submission_id)
        require_student_submission_access(submission, current_user)

        if current_user.role != UserRole.STUDENT:
            await require_course_access(repositories, course, current_user)

        return submission
