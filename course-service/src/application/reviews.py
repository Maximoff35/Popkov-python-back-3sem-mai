"""Business rules for reviews use cases."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

from src.application.access import (
    find_submission_context,
    require_course_professor,
    require_student_submission_access,
)
from src.application.errors import (
    Conflict,
    InconsistentState,
    InvalidInput,
    ResourceNotFound,
)
from src.application.idempotency import (
    IdempotencyRequest,
    get_idempotent,
    save_idempotent,
)
from src.application.ports import UnitOfWorkFactory
from src.schemas.models import (
    Review,
    ReviewCreate,
    ReviewPatch,
    SubmissionStatus,
    User,
    UserRole,
)


async def get_review(
    submission_id: UUID,
    unit_of_work: UnitOfWorkFactory,
    current_user: User,
) -> Review:
    """Return a review for a submission."""

    async with unit_of_work() as transaction:
        repositories = transaction.repositories
        submission, course = await find_submission_context(repositories, submission_id)
        require_student_submission_access(submission, current_user)

        if current_user.role == UserRole.PROFESSOR:
            require_course_professor(course, current_user)

        review = await repositories.reviews.get(submission_id)

        if review is None:
            raise ResourceNotFound("Review not found")

        return review


async def create_review(
    submission_id: UUID,
    body: ReviewCreate,
    unit_of_work: UnitOfWorkFactory,
    current_user: User,
    idempotency: IdempotencyRequest,
) -> Review:
    """Save a final review after automatic grading has completed."""

    async with unit_of_work(write=True) as transaction:
        repositories = transaction.repositories
        submission, course = await find_submission_context(repositories, submission_id)
        require_course_professor(course, current_user)

        cached = await get_idempotent(
            repositories.idempotency,
            idempotency,
            current_user.id,
            body,
            Review,
        )

        if cached is not None:
            return cached

        if await repositories.reviews.get(submission_id) is not None:
            raise Conflict("Review already exists", code="REVIEW_ALREADY_EXISTS")

        if submission.status != SubmissionStatus.COMPLETED:
            raise Conflict(
                "Automatic grading is not complete", code="AUTO_CHECK_NOT_COMPLETED"
            )

        auto_score = await repositories.scores.get(submission.id)
        if auto_score is None:
            raise InconsistentState("Completed submission has no score")

        review = Review(
            id=uuid4(),
            submission_id=submission.id,
            auto_score=auto_score,
            final_score=body.final_score,
            comment=body.comment,
            professor_id=current_user.id,
            reviewed_at=datetime.now(timezone.utc),
        )

        await repositories.reviews.put(submission_id, review)

        await save_idempotent(
            repositories.idempotency,
            idempotency,
            current_user.id,
            body,
            review,
        )

        await transaction.commit()
        return review


async def patch_review(
    submission_id: UUID,
    body: ReviewPatch,
    unit_of_work: UnitOfWorkFactory,
    current_user: User,
) -> Review:
    """Update a review."""

    changes = body.model_dump(exclude_unset=True)

    if not changes:
        raise InvalidInput("Empty update")

    if "final_score" in changes and changes["final_score"] is None:
        raise InvalidInput("Final score cannot be null")

    async with unit_of_work(write=True) as transaction:
        repositories = transaction.repositories
        _, course = await find_submission_context(repositories, submission_id)

        require_course_professor(course, current_user)

        review = await repositories.reviews.get(submission_id)

        if review is None:
            raise ResourceNotFound("Review not found")

        updated = review.model_copy(
            update={
                **changes,
                "reviewed_at": datetime.now(timezone.utc),
            }
        )

        await repositories.reviews.put(submission_id, updated)

        await transaction.commit()
        return updated
