"""FastAPI routes for reviews."""

from fastapi import APIRouter

from src.application import reviews as use_cases
from src.schemas.models import Review, ReviewCreate, ReviewPatch
from src.web.api.parameters import ResourceId
from src.web.dependencies import IdempotencyDep, UnitOfWorkDep
from src.web.security import CurrentUserDep

router = APIRouter(
    prefix="/api/v1/submissions",
    tags=["Reviews"],
)


@router.get("/{id}/review", response_model=Review)
async def get_review(
    submission_id: ResourceId,
    unit_of_work: UnitOfWorkDep,
    current_user: CurrentUserDep,
) -> Review:
    """Return a review for a submission."""
    return await use_cases.get_review(submission_id, unit_of_work, current_user)


@router.post(
    "/{id}/review",
    response_model=Review,
    status_code=201,
)
async def create_review(
    submission_id: ResourceId,
    body: ReviewCreate,
    unit_of_work: UnitOfWorkDep,
    current_user: CurrentUserDep,
    idempotency: IdempotencyDep,
) -> Review:
    """Save a final review after automatic grading has completed."""
    return await use_cases.create_review(
        submission_id, body, unit_of_work, current_user, idempotency
    )


@router.patch("/{id}/review", response_model=Review)
async def patch_review(
    submission_id: ResourceId,
    body: ReviewPatch,
    unit_of_work: UnitOfWorkDep,
    current_user: CurrentUserDep,
) -> Review:
    """Update a review."""
    return await use_cases.patch_review(submission_id, body, unit_of_work, current_user)
