"""Exercise grading notifications against a migrated SQLite database."""

import asyncio
from functools import partial
from uuid import uuid4

import pytest

from src.application.errors import Conflict
from src.application.grading import process_submission, receive_grade
from src.application.ports import SubmissionAccepted
from src.infrastructure.database.session import make_engine, make_session_factory
from src.infrastructure.database.uow import SqlUnitOfWork
from src.schemas.models import GradeEvent, SubmissionStatus
from tests import test_sql_transactions

submission_case = test_sql_transactions.submission_case


async def assert_completed(factory, event):
    async with factory() as tx:
        repos = tx.repositories
        submission = await repos.submissions.get(event.submission_id)
        assert submission.status == SubmissionStatus.COMPLETED
        assert await repos.scores.get(submission.id) == event.score
        assert await repos.grading_events.list() == [event]
        assert await repos.outbox.list() == []


@pytest.mark.asyncio
async def test_webhook_zero_wins_over_late_grader_response(submission_case):
    factory, submit, _ = submission_case
    submission = await submit(uuid4())
    event = GradeEvent(id=uuid4(), submission_id=submission.id, score=0)
    started = asyncio.Event()
    release = asyncio.Event()

    class DelayedGrader:
        async def evaluate(self, content, *, submission_id=None):
            started.set()
            await release.wait()
            return 95

    worker = asyncio.create_task(
        process_submission(factory, DelayedGrader(), SubmissionAccepted(submission.id))
    )
    try:
        await asyncio.wait_for(started.wait(), timeout=3)
        async with factory() as tx:
            current = await tx.repositories.submissions.get(submission.id)
            assert current.status == SubmissionStatus.PROCESSING
        assert await receive_grade(factory, event) is False
        await assert_completed(factory, event)
    finally:
        release.set()
        await worker
    await assert_completed(factory, event)


@pytest.mark.asyncio
async def test_failed_event_insert_rolls_back_and_allows_retry(submission_case):
    factory, submit, engine = submission_case
    submission = await submit(uuid4())
    event = GradeEvent(id=uuid4(), submission_id=submission.id, score=74)
    async with engine.begin() as connection:
        await connection.exec_driver_sql(
            "CREATE TRIGGER reject_grade BEFORE INSERT ON grading_events "
            "BEGIN SELECT RAISE(ABORT, 'grade insert failed'); END"
        )
    with pytest.raises(Conflict) as error:
        await receive_grade(factory, event)
    assert "grade insert failed" in str(error.value.__cause__)
    async with factory() as tx:
        repos = tx.repositories
        assert await repos.submissions.get(submission.id) == submission
        assert await repos.scores.get(submission.id) is None
        assert await repos.grading_events.list() == []
        assert await repos.outbox.list() == [SubmissionAccepted(submission.id)]
    async with engine.begin() as connection:
        await connection.exec_driver_sql("DROP TRIGGER reject_grade")
    assert await receive_grade(factory, event) is False
    await assert_completed(factory, event)


@pytest.mark.asyncio
async def test_parallel_delivery_and_restart(submission_case, migrated_db):
    factory, submit, engine = submission_case
    submission = await submit(uuid4())
    event = GradeEvent(id=uuid4(), submission_id=submission.id, score=100)
    results = await asyncio.gather(
        receive_grade(factory, event), receive_grade(factory, event)
    )
    assert sorted(results) == [False, True]
    await assert_completed(factory, event)

    await engine.dispose()
    reopened = make_engine(migrated_db)
    try:
        new_factory = partial(SqlUnitOfWork, make_session_factory(reopened))
        assert await receive_grade(new_factory, event) is True
        await assert_completed(new_factory, event)
    finally:
        await reopened.dispose()
