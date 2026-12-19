"""Use-case and transaction tests without FastAPI or an HTTP grading server."""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest

from src.application.errors import Conflict, GradingUnavailable
from src.application.grading import process_submission
from src.application.idempotency import IdempotencyRequest
from src.application.ports import SubmissionAccepted
from src.application.reviews import create_review
from src.application.submissions import create_submission
from src.core.external_client import ExternalServiceClient
from src.infrastructure.grading import HttpGrader, OutboxWorker
from src.infrastructure.memory import MemoryRepository, MemoryState, MemoryStorage
from src.schemas.models import (
    Assignment,
    Course,
    CourseStatus,
    ReviewCreate,
    Submission,
    SubmissionCreate,
    SubmissionStatus,
    User,
    UserRole,
)


@dataclass(frozen=True)
class Scenario:
    storage: MemoryStorage
    assignment: Assignment
    student: User
    professor: User


@pytest.fixture
def scenario():
    """Provide one course and an enrolled student."""
    now = datetime.now(timezone.utc)
    professor = User(
        id=1,
        full_name="Test instructor",
        email="instructor@example.com",
        role=UserRole.PROFESSOR,
        created_at=now,
    )
    student = User(
        id=2,
        full_name="Test student",
        email="student@example.com",
        role=UserRole.STUDENT,
        created_at=now,
    )
    course = Course(
        id=uuid4(),
        title="Backend development and testing",
        description=(
            "A course covering transactional persistence " "and asynchronous code."
        ),
        professor_id=professor.id,
        status=CourseStatus.PUBLISHED,
        created_at=now,
        updated_at=now,
    )
    assignment = Assignment(
        id=uuid4(),
        course_id=course.id,
        title="Submit a solution",
        description="Implement an isolated scenario and test it.",
        created_at=now,
        updated_at=now,
    )
    state = MemoryState(
        users={professor.id: professor, student.id: student},
        courses={course.id: course},
        enrollments={course.id: {student.id}},
        assignments={assignment.id: assignment},
        next_user_id=3,
    )
    return Scenario(MemoryStorage(state), assignment, student, professor)


async def submit(scenario, key=None):
    """Invoke the business scenario directly with a valid solution."""
    assignment_id = scenario.assignment.id
    return await create_submission(
        assignment_id,
        SubmissionCreate(content="The complete solution"),
        scenario.storage.transaction,
        scenario.student,
        key or IdempotencyRequest(f"/assignments/{assignment_id}/submissions", uuid4()),
    )


@pytest.mark.asyncio
async def test_failure_leaves_no_submission_replay_or_event(scenario, monkeypatch):
    put_record = MemoryRepository.put

    async def fail_on_outbox(repository, key, value):
        if isinstance(value, SubmissionAccepted):
            raise RuntimeError("outbox write failed")
        await put_record(repository, key, value)

    monkeypatch.setattr(MemoryRepository, "put", fail_on_outbox)

    with pytest.raises(RuntimeError, match="outbox write failed"):
        await submit(scenario)

    async with scenario.storage.transaction() as transaction:
        assert await transaction.repositories.submissions.list() == []
        assert await transaction.repositories.idempotency.list() == []
        assert await transaction.repositories.outbox.list() == []


@pytest.mark.asyncio
async def test_rollback_after_commit_preparation_releases_the_lock(scenario):
    factory = scenario.storage.transaction
    with pytest.raises(RuntimeError, match="abort before transaction exit"):
        async with factory() as transaction:
            await transaction.repositories.users.discard(scenario.student.id)
            await transaction.commit()
            raise RuntimeError("abort before transaction exit")

    async with factory() as transaction:
        assert await transaction.repositories.users.get(scenario.student.id) is not None


@pytest.mark.asyncio
async def test_concurrent_submissions_respect_attempt_limit(scenario):
    results = await asyncio.gather(
        *(submit(scenario) for _ in range(4)), return_exceptions=True
    )

    accepted = [item for item in results if isinstance(item, Submission)]
    conflicts = [item for item in results if isinstance(item, Conflict)]
    assert sorted(item.attempt_number for item in accepted) == [1, 2, 3]
    assert [item.code for item in conflicts] == ["SUBMISSION_LIMIT_EXCEEDED"]
    async with scenario.storage.transaction() as transaction:
        assert len(await transaction.repositories.outbox.list()) == 3


@pytest.mark.asyncio
async def test_replay_and_second_delivery_do_not_grade_twice(scenario):
    key = IdempotencyRequest("same submission request", uuid4())
    first, replay = await asyncio.gather(submit(scenario, key), submit(scenario, key))
    assert first == replay
    assert first.status == SubmissionStatus.SUBMITTED
    factory = scenario.storage.transaction

    async with factory() as transaction:
        assert await transaction.repositories.outbox.list() == [
            SubmissionAccepted(first.id)
        ]

    grader = AsyncMock()
    grader.evaluate.return_value = 0
    worker = OutboxWorker(factory, grader, max_concurrency=2)
    await asyncio.gather(worker.drain(), worker.drain())
    await process_submission(factory, grader, SubmissionAccepted(first.id))
    grader.evaluate.assert_awaited_once_with(first.content, submission_id=first.id)

    async with factory() as transaction:
        assert await transaction.repositories.outbox.list() == []
        assert await transaction.repositories.scores.get(first.id) == 0
        stored = await transaction.repositories.submissions.get(first.id)
        assert stored.status == SubmissionStatus.COMPLETED

    review = await create_review(
        first.id,
        ReviewCreate(final_score=85),
        factory,
        scenario.professor,
        IdempotencyRequest("create review", uuid4()),
    )
    assert review.auto_score == 0
    assert review.final_score == 85


@pytest.mark.asyncio
async def test_worker_releases_storage_during_grading_and_records_failure(scenario):
    submission = await submit(scenario)
    factory = scenario.storage.transaction
    started = asyncio.Event()
    release = asyncio.Event()
    grader = AsyncMock()

    async def fail_after_wait(_content, *, submission_id):
        assert submission_id == submission.id
        started.set()
        await release.wait()
        raise GradingUnavailable("grading failed")

    grader.evaluate.side_effect = fail_after_wait
    worker = OutboxWorker(factory, grader, max_concurrency=1)
    stop = asyncio.Event()
    relay = asyncio.create_task(worker.run(stop))
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
        async with asyncio.timeout(1), factory() as transaction:
            processing = await transaction.repositories.submissions.get(submission.id)
            assert processing.status == SubmissionStatus.PROCESSING
    finally:
        stop.set()
        release.set()
        await asyncio.wait_for(relay, timeout=1)

    async with factory() as transaction:
        assert await transaction.repositories.outbox.list() == []
        assert await transaction.repositories.scores.get(submission.id) is None
        stored = await transaction.repositories.submissions.get(submission.id)
        assert stored.status == SubmissionStatus.FAILED


@pytest.mark.asyncio
async def test_open_circuit_preserves_outbox_until_recovery(scenario, monkeypatch):
    """A submission blocked by the circuit can be graded once it recovers."""
    now = 0.0
    monkeypatch.setattr("src.core.external_client.monotonic", lambda: now)
    send = AsyncMock(
        side_effect=[httpx.Response(503), httpx.Response(200, json={"score": 87})]
    )
    client = ExternalServiceClient(
        "http://testserver/grade",
        transport=httpx.MockTransport(send),
        retries=0,
        breaker_threshold=1,
        breaker_cooldown=5,
    )
    grader = HttpGrader(client)
    factory = scenario.storage.transaction
    worker = OutboxWorker(factory, grader, max_concurrency=1, cooldown=5)
    try:
        await submit(scenario)
        await worker.drain()
        assert client.breaker.state == "OPEN"

        pending = await submit(scenario)
        await worker.drain()
        send.assert_awaited_once()
        async with factory() as transaction:
            repos = transaction.repositories
            assert await repos.outbox.list() == [SubmissionAccepted(pending.id)]
            assert await repos.scores.get(pending.id) is None

        now = 5.0
        await worker.drain()
        assert send.await_count == 2
        assert client.breaker.state == "CLOSED"
        async with factory() as transaction:
            repos = transaction.repositories
            assert await repos.outbox.list() == []
            assert await repos.scores.get(pending.id) == 87
            stored = await repos.submissions.get(pending.id)
            assert stored.status == SubmissionStatus.COMPLETED
    finally:
        await grader.close()
