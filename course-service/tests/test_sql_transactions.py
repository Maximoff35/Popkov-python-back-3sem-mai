"""Verify concurrent attempts and atomic outbox writes on migrated SQLite."""

import asyncio
from functools import partial
from uuid import uuid4

import pytest
import pytest_asyncio

from src.application.errors import Conflict
from src.application.idempotency import IdempotencyRequest
from src.application.submissions import create_submission
from src.infrastructure.database.session import make_engine, make_session_factory
from src.infrastructure.database.uow import SqlUnitOfWork
from src.schemas.models import Assignment, Submission, SubmissionCreate
from tests.test_course_queries import seed_courses


@pytest_asyncio.fixture
async def submission_case(migrated_db):
    engine = make_engine(migrated_db)
    factory = partial(SqlUnitOfWork, make_session_factory(engine))
    try:
        _, student, courses = await seed_courses(factory, 2)
        course = courses[0]
        assignment = Assignment(
            id=uuid4(),
            course_id=course.id,
            title="Async SQL",
            description="Save a submission.",
            created_at=course.created_at,
            updated_at=course.updated_at,
        )
        async with factory(write=True) as tx:
            await tx.repositories.assignments.put(assignment.id, assignment)
            await tx.commit()

        path = f"/api/v1/assignments/{assignment.id}/submissions"

        async def submit(key):
            return await create_submission(
                assignment.id,
                SubmissionCreate(content="My solution"),
                factory,
                student,
                IdempotencyRequest(path, key),
            )

        yield factory, submit, engine
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_concurrent_replay_creates_one_event(submission_case):
    factory, submit, _ = submission_case
    key = uuid4()
    first, replay = await asyncio.gather(submit(key), submit(key))
    assert first == replay
    async with factory() as tx:
        assert await tx.repositories.submissions.list() == [first]
        assert len(await tx.repositories.idempotency.list()) == 1
        events = await tx.repositories.outbox.list()
        assert [event.submission_id for event in events] == [first.id]


@pytest.mark.asyncio
async def test_concurrent_distinct_attempts_respect_limit(submission_case):
    factory, submit, _ = submission_case
    results = await asyncio.gather(
        *(submit(uuid4()) for _ in range(4)), return_exceptions=True
    )
    saved = [item for item in results if isinstance(item, Submission)]
    conflicts = [item for item in results if isinstance(item, Conflict)]
    assert sorted(item.attempt_number for item in saved) == [1, 2, 3]
    assert [error.code for error in conflicts] == ["SUBMISSION_LIMIT_EXCEEDED"]
    async with factory() as tx:
        events = await tx.repositories.outbox.list()
        assert {event.submission_id for event in events} == {item.id for item in saved}
        assert len(await tx.repositories.submissions.list()) == 3
        assert len(await tx.repositories.idempotency.list()) == 3


@pytest.mark.asyncio
async def test_failed_outbox_insert_rolls_back_submission(submission_case):
    factory, submit, engine = submission_case
    async with engine.begin() as connection:
        await connection.exec_driver_sql(
            "CREATE TRIGGER reject_event BEFORE INSERT ON outbox "
            "BEGIN SELECT RAISE(ABORT, 'outbox write failed'); END"
        )
    with pytest.raises(Conflict) as error:
        await submit(uuid4())
    assert "outbox write failed" in str(error.value.__cause__)
    async with factory() as tx:
        assert await tx.repositories.submissions.list() == []
        assert await tx.repositories.idempotency.list() == []
        assert await tx.repositories.outbox.list() == []


@pytest.mark.asyncio
async def test_commit_is_deferred_until_clean_exit(submission_case):
    """A flushed deletion must be reversible, even after calling commit()."""
    factory, _, _ = submission_case
    unit = factory(write=True)
    async with unit:
        users = await unit.repositories.users.list()
        student = next(u for u in users if u.role == "student")
        enrollments = unit.repositories.enrollments
        (course_id,) = await enrollments.course_ids_for_student(student.id)
        await unit.repositories.enrollments.withdraw(course_id, student.id)

    with pytest.raises(RuntimeError, match="abort before exit"):
        async with unit:
            enrollments = unit.repositories.enrollments
            assert student.id in await enrollments.members(course_id)
            await enrollments.withdraw(course_id, student.id)
            await unit.commit()
            raise RuntimeError("abort before exit")

    with pytest.raises(RuntimeError, match="closed"):
        await unit.commit()
    async with factory() as tx:
        assert student.id in await tx.repositories.enrollments.members(course_id)
