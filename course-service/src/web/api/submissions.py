"""Submission API endpoints."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import (
    APIRouter,
    BackgroundTasks,
    HTTPException,
    Request,
)

from src.core.external_client import ExternalServiceClient, ExternalServiceError
from src.core.idempotency import IdempotencyDep, get_idempotent, save_idempotent
from src.core.security import CurrentUserDep
from src.core.storage import MemoryStorage, StorageDep
from src.schemas.models import (
    Course,
    Submission,
    SubmissionCreate,
    Submissions,
    SubmissionStatus,
    User,
    UserRole,
)
from src.web.api.assignments import get_assignment_or_404
from src.web.api.courses import (
    _get_course,
    _require_course_access,
)
from src.web.api.parameters import ListDep, ResourceId, paginate
from src.web.errors import ApiError

assignment_router = APIRouter(
    prefix="/api/v1/assignments",
    tags=["Submissions"],
)

submission_router = APIRouter(
    prefix="/api/v1/submissions",
    tags=["Submissions"],
)


def get_submission_context(
    storage: MemoryStorage, submission_id: UUID
) -> tuple[Submission, Course]:
    """Find a submission and the course that owns its assignment."""
    submission = storage.submissions.get(submission_id)
    if submission is None:
        raise HTTPException(404, "Submission not found")

    assignment = get_assignment_or_404(storage, submission.assignment_id)
    return submission, _get_course(storage, assignment.course_id)


def require_student_submission_access(submission: Submission, user: User) -> None:
    """Prevent students from reading another student's submission or review."""
    if user.role == UserRole.STUDENT and submission.student_id != user.id:
        raise HTTPException(403, "Access denied")


@assignment_router.get(
    "/{id}/submissions",
    response_model=Submissions,
)
async def get_submissions(
    assignment_id: ResourceId,
    storage: StorageDep,
    current_user: CurrentUserDep,
    query: ListDep,
    status: SubmissionStatus | None = None,
) -> Submissions:
    """Return submissions for an assignment."""

    async with storage.lock:
        assignment = get_assignment_or_404(storage, assignment_id)

        course = _get_course(storage, assignment.course_id)
        _require_course_access(storage, course, current_user)

        submissions = [
            submission
            for submission in storage.submissions.values()
            if submission.assignment_id == assignment_id
        ]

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
            raise HTTPException(422, "Unsupported sort field")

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


async def _grade_submission(
    storage: MemoryStorage,
    grader: ExternalServiceClient,
    submission: Submission,
) -> None:
    async with storage.lock:
        storage.submissions[submission.id] = submission.model_copy(
            update={"status": SubmissionStatus.PROCESSING},
        )

    try:
        score = await grader.evaluate(submission.content)
    except ExternalServiceError:
        score = None

    async with storage.lock:
        if score is None:
            status = SubmissionStatus.FAILED
        else:
            storage.submission_scores[submission.id] = score
            status = SubmissionStatus.COMPLETED

        storage.submissions[submission.id] = submission.model_copy(
            update={"status": status},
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
    storage: StorageDep,
    current_user: CurrentUserDep,
    idempotency: IdempotencyDep,
    background_tasks: BackgroundTasks,
    request: Request,
) -> Submission:
    """Submit an assignment solution."""

    if current_user.role != UserRole.STUDENT:
        raise HTTPException(
            403,
            "Only students can submit assignments",
        )

    async with storage.lock:
        cached = get_idempotent(storage, idempotency, current_user.id, body, Submission)
        if cached is not None:
            return cached

        assignment = get_assignment_or_404(storage, assignment_id)

        course = _get_course(storage, assignment.course_id)

        students = storage.course_students.get(course.id, set())

        if current_user.id not in students:
            raise HTTPException(
                403,
                "Student is not enrolled in this course",
            )

        previous_attempts = sum(
            1
            for submission in storage.submissions.values()
            if submission.assignment_id == assignment_id
            and submission.student_id == current_user.id
        )

        if previous_attempts >= 3:
            raise ApiError(
                409,
                "SUBMISSION_LIMIT_EXCEEDED",
                "Maximum number of attempts reached",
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

        storage.submissions[submission.id] = submission

        save_idempotent(storage, idempotency, current_user.id, body, submission)
        background_tasks.add_task(
            _grade_submission,
            storage,
            request.app.state.grader,
            submission,
        )
        return submission


@submission_router.get(
    "/{id}",
    response_model=Submission,
)
async def get_submission(
    submission_id: ResourceId,
    storage: StorageDep,
    current_user: CurrentUserDep,
) -> Submission:
    """Return a submission by ID."""

    async with storage.lock:
        submission, course = get_submission_context(storage, submission_id)
        require_student_submission_access(submission, current_user)

        if current_user.role != UserRole.STUDENT:
            _require_course_access(storage, course, current_user)

        return submission
