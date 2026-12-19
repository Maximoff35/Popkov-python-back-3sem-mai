"""Handle a committed submission event and apply its automatic score."""

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

from src.application.errors import (
    Conflict,
    GradingDeferred,
    GradingTransient,
    GradingUnavailable,
    InconsistentState,
    ResourceNotFound,
)
from src.application.ports import Grader, SubmissionAccepted, UnitOfWorkFactory
from src.schemas.models import GradeEvent, SubmissionStatus


@dataclass(frozen=True)
class DeliveryPolicy:
    """Bound deliveries even when the API publishes the same job again."""

    max_retries: int
    lease_seconds: float
    cooldown: float


async def process_submission(
    unit_of_work: UnitOfWorkFactory,
    grader: Grader,
    event: SubmissionAccepted,
    *,
    policy: DeliveryPolicy | None = None,
) -> float | None:
    """Grade outside the transaction. Return a delay only for a queued retry."""
    started = await _start_grading(unit_of_work, event.submission_id, policy)
    if started is None:
        return None

    claim, content = started
    retry_in = None
    deferred = False
    score = None
    try:
        score = await grader.evaluate(content, submission_id=claim.submission_id)
    except GradingDeferred:
        if policy is None:
            raise
        # An open circuit rejected this call before any HTTP request was made.
        deferred = True
        retry_in = policy.cooldown
    except GradingTransient:
        if policy is not None and claim.attempts <= policy.max_retries:
            retry_in = float(2 ** (claim.attempts - 1))
    except GradingUnavailable:
        # A permanent failure, such as a rejected request, ends grading.
        pass

    return await _finish_grading(
        unit_of_work, claim, score, retry_in, deferred=deferred
    )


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
    unit_of_work: UnitOfWorkFactory, submission_id: UUID, policy: DeliveryPolicy | None
) -> tuple[SubmissionAccepted, str] | None:
    async with unit_of_work(write=True) as transaction:
        repositories = transaction.repositories
        claim = await repositories.outbox.get(submission_id)
        now = datetime.now(UTC)
        if claim is None or (claim.lease_until and claim.lease_until > now):
            return None

        submission = await repositories.submissions.get(submission_id)
        if submission is None:
            raise InconsistentState("Outbox references a missing submission")

        if submission.status in {SubmissionStatus.COMPLETED, SubmissionStatus.FAILED}:
            await repositories.outbox.discard(submission_id)
            await transaction.commit()
            return None

        if policy is not None:
            if claim.attempts > policy.max_retries:
                # The last worker may have died before recording its result.
                failed = submission.model_copy(
                    update={"status": SubmissionStatus.FAILED}
                )
                await repositories.submissions.put(submission_id, failed)
                await repositories.outbox.discard(submission_id)
                await transaction.commit()
                return None
            claim = replace(
                claim,
                attempts=claim.attempts + 1,
                lease_until=now + timedelta(seconds=policy.lease_seconds),
            )
            await repositories.outbox.put(submission_id, claim)

        await repositories.submissions.put(
            submission_id,
            submission.model_copy(update={"status": SubmissionStatus.PROCESSING}),
        )
        await transaction.commit()
        return claim, submission.content


async def _finish_grading(
    unit_of_work: UnitOfWorkFactory,
    claim: SubmissionAccepted,
    score: int | None,
    retry_in: float | None,
    *,
    deferred: bool,
) -> float | None:
    submission_id = claim.submission_id
    async with unit_of_work(write=True) as transaction:
        repositories = transaction.repositories
        # A webhook or a newer attempt may have taken over during the HTTP call.
        if await repositories.outbox.get(submission_id) != claim:
            return None
        if retry_in is not None:
            resume_at = datetime.now(UTC) + timedelta(seconds=retry_in)
            attempts = claim.attempts - 1 if deferred else claim.attempts
            await repositories.outbox.put(
                submission_id, replace(claim, attempts=attempts, lease_until=resume_at)
            )
            await transaction.commit()
            # Let the publisher resume deferred work without consuming a Celery retry.
            return None if deferred else retry_in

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
    return None
