"""Review API endpoints."""

from datetime import datetime, timezone
from uuid import uuid4

from fastapi import APIRouter, HTTPException

from src.core.idempotency import IdempotencyDep, get_idempotent, save_idempotent
from src.core.security import CurrentUserDep
from src.core.storage import StorageDep
from src.schemas.models import (
    Review,
    ReviewCreate,
    ReviewPatch,
    SubmissionStatus,
    UserRole,
)
from src.web.api.courses import _require_course_professor
from src.web.api.parameters import ResourceId
from src.web.api.submissions import (
    get_submission_context,
    require_student_submission_access,
)
from src.web.errors import ApiError

router = APIRouter(
    prefix="/api/v1/submissions",
    tags=["Reviews"],
)


@router.get("/{id}/review", response_model=Review)
async def get_review(
    submission_id: ResourceId,
    storage: StorageDep,
    current_user: CurrentUserDep,
) -> Review:
    """Return a review for a submission."""

    async with storage.lock:
        submission, course = get_submission_context(storage, submission_id)
        require_student_submission_access(submission, current_user)

        if current_user.role == UserRole.PROFESSOR:
            _require_course_professor(course, current_user)

        review = storage.reviews.get(submission_id)

        if review is None:
            raise HTTPException(404, "Review not found")

        return review


@router.post(
    "/{id}/review",
    response_model=Review,
    status_code=201,
)
async def create_review(
    submission_id: ResourceId,
    body: ReviewCreate,
    storage: StorageDep,
    current_user: CurrentUserDep,
    idempotency: IdempotencyDep,
) -> Review:
    """Save a final review after automatic grading has completed."""

    async with storage.lock:
        submission, course = get_submission_context(storage, submission_id)
        _require_course_professor(course, current_user)

        cached = get_idempotent(
            storage,
            idempotency,
            current_user.id,
            body,
            Review,
        )

        if cached is not None:
            return cached

        if submission_id in storage.reviews:
            raise ApiError(409, "REVIEW_ALREADY_EXISTS", "Review already exists")

        if submission.status != SubmissionStatus.COMPLETED:
            raise ApiError(
                409,
                "AUTO_CHECK_NOT_COMPLETED",
                "Automatic grading is not complete",
            )

        auto_score = storage.submission_scores[submission.id]

        review = Review(
            id=uuid4(),
            submission_id=submission.id,
            auto_score=auto_score,
            final_score=body.final_score,
            comment=body.comment,
            professor_id=current_user.id,
            reviewed_at=datetime.now(timezone.utc),
        )

        storage.reviews[submission_id] = review

        save_idempotent(
            storage,
            idempotency,
            current_user.id,
            body,
            review,
        )

        return review


@router.patch("/{id}/review", response_model=Review)
async def patch_review(
    submission_id: ResourceId,
    body: ReviewPatch,
    storage: StorageDep,
    current_user: CurrentUserDep,
) -> Review:
    """Update a review."""

    changes = body.model_dump(exclude_unset=True)

    if not changes:
        raise HTTPException(422, "Empty update")

    if "final_score" in changes and changes["final_score"] is None:
        raise HTTPException(
            422,
            "Final score cannot be null",
        )

    async with storage.lock:
        _, course = get_submission_context(storage, submission_id)

        _require_course_professor(course, current_user)

        review = storage.reviews.get(submission_id)

        if review is None:
            raise HTTPException(404, "Review not found")

        updated = review.model_copy(
            update={
                **changes,
                "reviewed_at": datetime.now(timezone.utc),
            }
        )

        storage.reviews[submission_id] = updated

        return updated
