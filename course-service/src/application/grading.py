"""Handle a committed submission event and apply its automatic score."""

from uuid import UUID

from src.application.errors import (
    Conflict,
    GradingUnavailable,
    InconsistentState,
    ResourceNotFound,
)
from src.application.ports import Grader, SubmissionAccepted, UnitOfWorkFactory
from src.schemas.models import GradeEvent, SubmissionStatus


async def process_submission(
    unit_of_work: UnitOfWorkFactory, grader: Grader, event: SubmissionAccepted
) -> None:
    """Grade an unacknowledged submission and save the outcome atomically."""
    content = await _start_grading(unit_of_work, event.submission_id)
    if content is None:
        return

    try:
        score = await grader.evaluate(content, submission_id=event.submission_id)
    except GradingUnavailable:
        score = None

    await _finish_grading(unit_of_work, event.submission_id, score)


async def receive_grade(unit_of_work: UnitOfWorkFactory, event: GradeEvent) -> bool:
    """Record a signed event and its effects together. Return True on replay."""
    async with unit_of_work(write=True) as transaction:
        repos = transaction.repositories
        previous = await repos.grading_events.get(event.id)
        if previous is not None:
            if event != previous:
                raise Conflict("Event ID reused with different data")
            return True

        submission = await repos.submissions.get(event.submission_id)
        if submission is None:
            raise ResourceNotFound("Submission not found")

        # The synchronous response and the webhook may arrive in either order.
        score = await repos.scores.get(submission.id)
        if score is not None and score != event.score:
            raise Conflict("A different automatic score is already recorded")
        if score is None:
            await repos.scores.put(submission.id, event.score)
        if submission.status != SubmissionStatus.COMPLETED:
            await repos.submissions.put(
                submission.id,
                submission.model_copy(update={"status": SubmissionStatus.COMPLETED}),
            )
        await repos.grading_events.put(event.id, event)
        await repos.outbox.discard(submission.id)
        await transaction.commit()
    return False


async def _start_grading(
    unit_of_work: UnitOfWorkFactory, submission_id: UUID
) -> str | None:
    async with unit_of_work(write=True) as transaction:
        repositories = transaction.repositories
        if await repositories.outbox.get(submission_id) is None:
            return None

        submission = await repositories.submissions.get(submission_id)
        if submission is None:
            raise InconsistentState("Outbox references a missing submission")

        if submission.status in {SubmissionStatus.COMPLETED, SubmissionStatus.FAILED}:
            await repositories.outbox.discard(submission_id)
            await transaction.commit()
            return None

        await repositories.submissions.put(
            submission_id,
            submission.model_copy(update={"status": SubmissionStatus.PROCESSING}),
        )
        await transaction.commit()
        return submission.content


async def _finish_grading(
    unit_of_work: UnitOfWorkFactory, submission_id: UUID, score: int | None
) -> None:
    async with unit_of_work(write=True) as transaction:
        repositories = transaction.repositories
        if await repositories.outbox.get(submission_id) is None:
            return

        submission = await repositories.submissions.get(submission_id)
        if submission is None:
            raise InconsistentState("Outbox references a missing submission")

        status = SubmissionStatus.FAILED
        if score is not None:
            await repositories.scores.put(submission_id, score)
            status = SubmissionStatus.COMPLETED

        await repositories.submissions.put(
            submission_id, submission.model_copy(update={"status": status})
        )
        await repositories.outbox.discard(submission_id)
        await transaction.commit()
