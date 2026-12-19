"""In-memory repositories with atomic publication of a transaction snapshot."""

import asyncio
from copy import deepcopy
from dataclasses import dataclass, field
from types import TracebackType
from typing import Generic, Self, TypeVar
from uuid import UUID

from src.application.ports import (
    IdempotencyKey,
    IdempotencyRecord,
    Repositories,
    SubmissionAccepted,
)
from src.schemas.models import Assignment, Course, GradeEvent, Review, Submission, User

K = TypeVar("K")
V = TypeVar("V")


class MemoryRepository(Generic[K, V]):
    """Adapt a transaction-local mapping to the repository protocol."""

    def __init__(self, records: dict[K, V]) -> None:
        self._records = records

    async def get(self, key: K) -> V | None:
        """Find one record in the transaction."""
        return self._records.get(key)

    async def list(self) -> list[V]:
        """Return the transaction's current records in insertion order."""
        return list(self._records.values())

    async def put(self, key: K, value: V) -> None:
        """Stage a record in the transaction."""
        self._records[key] = value

    async def discard(self, key: K) -> None:
        """Stage removal of a record."""
        self._records.pop(key, None)


@dataclass
# One snapshot covers every record that must participate in the same commit.
# pylint: disable-next=too-many-instance-attributes
class MemoryState:
    """Collections that are published together, without lock or I/O resources."""

    users: dict[int, User] = field(default_factory=dict)
    courses: dict[UUID, Course] = field(default_factory=dict)
    enrollments: dict[UUID, set[int]] = field(default_factory=dict)
    assignments: dict[UUID, Assignment] = field(default_factory=dict)
    submissions: dict[UUID, Submission] = field(default_factory=dict)
    scores: dict[UUID, int] = field(default_factory=dict)
    reviews: dict[UUID, Review] = field(default_factory=dict)
    idempotency: dict[IdempotencyKey, IdempotencyRecord] = field(default_factory=dict)
    outbox: dict[UUID, SubmissionAccepted] = field(default_factory=dict)
    grading_events: dict[UUID, GradeEvent] = field(default_factory=dict)
    next_user_id: int = 1


class MemoryUsers(MemoryRepository[int, User]):
    """Store users and allocate IDs from the transaction snapshot."""

    def __init__(self, state: MemoryState) -> None:
        super().__init__(state.users)
        self._state = state

    async def next_id(self) -> int:
        """Reserve an identifier that is committed with the user."""
        user_id = self._state.next_user_id
        self._state.next_user_id += 1
        return user_id


class MemoryEnrollments:
    """Implement course membership queries over transaction-local sets."""

    def __init__(self, records: dict[UUID, set[int]]) -> None:
        self._records = records

    async def members(self, course_id: UUID) -> frozenset[int]:
        """Return a read-only view of the current member IDs."""
        return frozenset(self._records.get(course_id, ()))

    async def course_ids_for_student(self, student_id: int) -> frozenset[UUID]:
        """Collect the courses in which the student is enrolled."""
        return frozenset(
            course_id
            for course_id, members in self._records.items()
            if student_id in members
        )

    async def has_student(self, student_id: int) -> bool:
        """Check membership across all courses."""
        return any(student_id in members for members in self._records.values())

    async def enroll(self, course_id: UUID, student_id: int) -> None:
        """Add the student to the transaction's enrollment set."""
        self._records.setdefault(course_id, set()).add(student_id)

    async def withdraw(self, course_id: UUID, student_id: int) -> None:
        """Remove a student from a course if the membership exists."""
        self._records.get(course_id, set()).discard(student_id)

    async def discard_course(self, course_id: UUID) -> None:
        """Stage removal of a course's enrollment set."""
        self._records.pop(course_id, None)


class MemorySubmissions(MemoryRepository[UUID, Submission]):
    """Implement queries used by submissions and dependent-resource checks."""

    async def for_assignment(self, assignment_id: UUID) -> list[Submission]:
        """Return records belonging to the requested assignment."""
        return [
            item
            for item in self._records.values()
            if item.assignment_id == assignment_id
        ]

    async def count_attempts(self, assignment_id: UUID, student_id: int) -> int:
        """Count attempts without exposing the storage mapping."""
        return sum(
            item.assignment_id == assignment_id and item.student_id == student_id
            for item in self._records.values()
        )

    async def has_student(self, student_id: int) -> bool:
        """Check whether the user has any submitted solutions."""
        return any(item.student_id == student_id for item in self._records.values())


@dataclass
class MemoryStorage:
    """The currently published state and the lock shared by all transactions."""

    state: MemoryState = field(default_factory=MemoryState)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def transaction(self, *, write: bool = False) -> "MemoryUnitOfWork":
        """Ignore write mode because all memory transactions share one lock."""
        del write
        return MemoryUnitOfWork(self)


class MemoryUnitOfWork:
    """Stage changes in a private snapshot and publish only after success."""

    def __init__(self, storage: MemoryStorage) -> None:
        self._storage = storage
        self._working: MemoryState | None = None
        self._prepared: MemoryState | None = None
        self._repositories: Repositories | None = None

    @property
    def repositories(self) -> Repositories:
        """Expose repositories only during an active transaction."""
        if self._repositories is None:
            raise RuntimeError("The unit of work is closed")
        return self._repositories

    async def __aenter__(self) -> Self:
        """Lock the store and bind all repositories to the same snapshot."""
        if self._working is not None:
            raise RuntimeError("The unit of work is already open")

        await self._storage.lock.acquire()
        # A failed snapshot setup must still release the shared lock.
        try:
            working = deepcopy(self._storage.state)
            self._repositories = Repositories(
                users=MemoryUsers(working),
                courses=MemoryRepository(working.courses),
                enrollments=MemoryEnrollments(working.enrollments),
                assignments=MemoryRepository(working.assignments),
                submissions=MemorySubmissions(working.submissions),
                scores=MemoryRepository(working.scores),
                reviews=MemoryRepository(working.reviews),
                idempotency=MemoryRepository(working.idempotency),
                outbox=MemoryRepository(working.outbox),
                grading_events=MemoryRepository(working.grading_events),
            )
        except BaseException:
            self._storage.lock.release()
            raise

        self._working = working
        return self

    async def commit(self) -> None:
        """Capture a version to publish when the operation exits successfully."""
        if self._working is None:
            raise RuntimeError("The unit of work is closed")
        self._prepared = deepcopy(self._working)

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        _exc: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        """Publish the committed snapshot or discard it after a failure."""
        try:
            if exc_type is None and self._prepared is not None:
                self._storage.state = self._prepared
        finally:
            self._working = self._prepared = None
            self._repositories = None
            self._storage.lock.release()
