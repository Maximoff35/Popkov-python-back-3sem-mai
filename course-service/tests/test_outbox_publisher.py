"""The SQL outbox survives publishing errors and slow workers."""

from datetime import UTC, datetime, timedelta
from unittest.mock import Mock
from uuid import uuid4

import pytest

from src.application.ports import SubmissionAccepted
from src.infrastructure.memory import MemoryStorage
from src.infrastructure.outbox_publisher import OutboxPublisher


@pytest.mark.asyncio
async def test_publish_after_commit_and_recover_a_lost_message(monkeypatch):
    factory = MemoryStorage().transaction
    event = SubmissionAccepted(uuid4())
    busy = SubmissionAccepted(uuid4(), 1, datetime.now(UTC) + timedelta(seconds=30))
    send = Mock(side_effect=[ConnectionError("offline"), None, None])
    publisher = OutboxPublisher(factory, send)
    clock = Mock(return_value=10)
    monkeypatch.setattr("src.infrastructure.outbox_publisher.monotonic", clock)
    async with factory(write=True) as tx:
        for record in (event, busy):
            await tx.repositories.outbox.put(record.submission_id, record)
        await tx.commit()
    with pytest.raises(ConnectionError):
        await publisher.drain()
    await publisher.drain()
    await publisher.drain()
    assert send.call_count == 2
    send.assert_called_with(str(event.submission_id))
    clock.return_value += 61
    await publisher.drain()
    assert send.call_count == 3
    async with factory(write=True) as tx:
        assert await tx.repositories.outbox.get(event.submission_id) == event
        await tx.repositories.outbox.discard(event.submission_id)
        await tx.commit()
    clock.return_value += 61
    await publisher.drain()
    assert send.call_count == 3


def test_celery_task_uses_the_requested_delay(monkeypatch):
    from src.infrastructure import celery_tasks

    runtime = Mock()
    runtime.grade.side_effect = [2.0, None]
    monkeypatch.setattr(celery_tasks, "runtime", lambda: runtime)
    task = celery_tasks.grade_submission
    retry = Mock(side_effect=RuntimeError("rescheduled"))
    monkeypatch.setattr(task, "retry", retry)
    submission_id = str(uuid4())
    with pytest.raises(RuntimeError, match="rescheduled"):
        task.run(submission_id)
    task.run(submission_id)
    runtime.grade.assert_called_with(submission_id)
    retry.assert_called_once_with(countdown=2.0)
