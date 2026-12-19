"""Verify Celery delivery leases and retry limits on migrated SQLite."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from unittest.mock import AsyncMock, Mock, call
from uuid import uuid4

import pytest

from src.application.errors import GradingDeferred, GradingTransient, GradingUnavailable
from src.application.grading import DeliveryPolicy, process_submission, receive_grade
from src.application.ports import SubmissionAccepted
from src.infrastructure.outbox_publisher import OutboxPublisher
from src.schemas.models import GradeEvent, SubmissionStatus
from tests import test_sql_transactions

pytestmark = pytest.mark.asyncio
submission_case = test_sql_transactions.submission_case
POLICY = DeliveryPolicy(max_retries=2, lease_seconds=30, cooldown=10)


async def assert_finished(factory, submission_id, score):
    async with factory() as tx:
        repos = tx.repositories
        current = await repos.submissions.get(submission_id)
        expected = (
            SubmissionStatus.FAILED if score is None else SubmissionStatus.COMPLETED
        )
        assert current.status == expected
        assert await repos.scores.get(submission_id) == score
        assert await repos.outbox.get(submission_id) is None


@pytest.mark.parametrize("webhook", [False, True])
async def test_duplicate_during_grading(submission_case, webhook):
    factory, submit, _ = submission_case
    submission = await submit(uuid4())
    started, release = asyncio.Event(), asyncio.Event()

    async def delayed(content, *, submission_id):
        started.set()
        await release.wait()
        return 95

    grader = AsyncMock()
    grader.evaluate.side_effect = delayed
    event = SubmissionAccepted(submission.id)
    deliver = partial(process_submission, factory, grader, event, policy=POLICY)
    worker = asyncio.create_task(deliver())
    try:
        async with asyncio.timeout(3):
            await started.wait()
            assert await deliver() is None
            if webhook:
                grade = GradeEvent(id=uuid4(), submission_id=submission.id, score=0)
                assert await receive_grade(factory, grade) is False
    finally:
        release.set()
        await worker
    grader.evaluate.assert_awaited_once_with(
        submission.content, submission_id=submission.id
    )
    await assert_finished(factory, submission.id, 0 if webhook else 95)


@pytest.mark.parametrize(
    "outcomes, score",
    [
        pytest.param([GradingTransient, 81], 81, id="recovery"),
        pytest.param([GradingTransient] * 3, None, id="retries-exhausted"),
        pytest.param([GradingUnavailable], None, id="permanent"),
    ],
)
async def test_bounded_retries(submission_case, outcomes, score):
    factory, submit, _ = submission_case
    submission = await submit(uuid4())
    grader = AsyncMock()
    grader.evaluate.side_effect = outcomes
    event = SubmissionAccepted(submission.id)
    deliver = partial(process_submission, factory, grader, event, policy=POLICY)
    for attempt in range(1, len(outcomes)):
        assert await deliver() > 0
        async with factory(write=True) as tx:
            pending = await tx.repositories.outbox.get(submission.id)
            assert pending.attempts == attempt
            assert pending.lease_until is not None
            expired = replace(
                pending, lease_until=datetime.now(UTC) - timedelta(seconds=1)
            )
            await tx.repositories.outbox.put(submission.id, expired)
            await tx.commit()

    assert await deliver() is None
    await assert_finished(factory, submission.id, score)
    assert await deliver() is None
    expected = call(submission.content, submission_id=submission.id)
    assert grader.evaluate.await_args_list == [expected] * len(outcomes)


async def test_open_circuit_preserves_last_attempt(submission_case, monkeypatch):
    factory, submit, _ = submission_case
    submission = await submit(uuid4())
    policy = replace(POLICY, max_retries=0)
    event = SubmissionAccepted(submission.id)
    grader = AsyncMock()
    grader.evaluate.side_effect = [GradingDeferred, 84]
    deliver = partial(process_submission, factory, grader, event, policy=policy)
    send = Mock()
    publisher = OutboxPublisher(factory, send)
    clock = Mock()
    clock.now.return_value = datetime.now(UTC)
    monkeypatch.setattr("src.application.grading.datetime", clock)
    monkeypatch.setattr("src.infrastructure.outbox_publisher.datetime", clock)
    monkeypatch.setattr("src.infrastructure.outbox_publisher.monotonic", lambda: 0.0)

    await publisher.drain()
    assert await deliver() is None
    resume_at = clock.now.return_value + timedelta(seconds=policy.cooldown)
    async with factory() as tx:
        pending = await tx.repositories.outbox.get(submission.id)
        assert pending == replace(event, lease_until=resume_at)
        stored = await tx.repositories.submissions.get(submission.id)
        assert stored.status == SubmissionStatus.PROCESSING

    # Neither a duplicate task nor a poll can bypass the cooldown.
    assert await deliver() is None
    await publisher.drain()
    send.assert_called_once_with(str(submission.id))
    assert grader.evaluate.await_count == 1

    clock.now.return_value = resume_at
    await publisher.drain()
    await publisher.drain()
    assert send.call_args_list == [call(str(submission.id))] * 2
    assert await deliver() is None
    await assert_finished(factory, submission.id, 84)
