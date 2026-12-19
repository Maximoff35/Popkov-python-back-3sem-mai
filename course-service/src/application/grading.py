"""Handle a committed submission event and apply its automatic score."""

from uuid import UUID

from src.application.errors import GradingUnavailable, InconsistentState
from src.application.ports import Grader, SubmissionAccepted, UnitOfWorkFactory
from src.schemas.models import SubmissionStatus


async def process_submission(
    unit_of_work: UnitOfWorkFactory, grader: Grader, event: SubmissionAccepted
) -> None:
    """Grade an unacknowledged submission and save the outcome atomically."""
    content = await _start_grading(unit_of_work, event.submission_id)
    if content is None:
        return

    try:
        score = await grader.evaluate(content)
    except GradingUnavailable:
        score = None

    await _finish_grading(unit_of_work, event.submission_id, score)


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
