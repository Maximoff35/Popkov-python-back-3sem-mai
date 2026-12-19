"""Interfaces required by Course Service use cases."""

from dataclasses import dataclass
from datetime import datetime
from types import TracebackType
from typing import Protocol, TypeVar
from uuid import UUID

from pydantic import BaseModel

from src.schemas.models import Assignment, Course, GradeEvent, Review, Submission, User

KeyT_contra = TypeVar("KeyT_contra", contravariant=True)
ValueT = TypeVar("ValueT")
IdempotencyKey = tuple[int, str, UUID]


@dataclass(frozen=True)
class IdempotencyRecord:
    """A request fingerprint and the original response returned for that key."""

    fingerprint: str
    result: BaseModel


@dataclass(frozen=True)
class SubmissionAccepted:
    """An accepted submission that needs automatic grading."""

    submission_id: UUID
    attempts: int = 0
    lease_until: datetime | None = None


class Repository(Protocol[KeyT_contra, ValueT]):
    """Persistence operations within one unit of work."""

    async def get(self, key: KeyT_contra) -> ValueT | None:
        """Find a record by key."""

    async def list(self) -> list[ValueT]:
        """Read the repository's records."""

    async def put(self, key: KeyT_contra, value: ValueT) -> None:
        """Insert or replace a record."""

    async def discard(self, key: KeyT_contra) -> None:
        """Remove a record if it exists."""


class CourseCache(Protocol):
    """The application only needs these three operations on course copies."""

    async def get(self, course_id: UUID) -> Course | None:
        """Return a cached copy or a miss."""

    async def put(self, course: Course) -> None:
        """Cache a course for a limited time."""

    async def discard(self, course_id: UUID) -> None:
        """Invalidate the cached copy."""


class UserRepository(Repository[int, User], Protocol):
    """User persistence and identifier allocation."""

    async def next_id(self) -> int:
        """Reserve the next user identifier in this transaction."""


class EnrollmentRepository(Protocol):
    """Persistence operations over course membership."""

    async def members(self, course_id: UUID) -> frozenset[int]:
        """Read the IDs of students enrolled in a course."""

    async def course_ids_for_student(self, student_id: int) -> frozenset[UUID]:
        """Read a student's course IDs in one operation."""

    async def has_student(self, student_id: int) -> bool:
        """Check whether a student is enrolled in any course."""

    async def enroll(self, course_id: UUID, student_id: int) -> None:
        """Add one course membership."""

    async def withdraw(self, course_id: UUID, student_id: int) -> None:
        """Remove one course membership."""

    async def discard_course(self, course_id: UUID) -> None:
        """Remove the enrollment collection for a deleted course."""


class SubmissionRepository(Repository[UUID, Submission], Protocol):
    """Queries about attempts and assignments used by the submission rules."""

    async def for_assignment(self, assignment_id: UUID) -> list[Submission]:
        """Read the submissions for one assignment."""

    async def count_attempts(self, assignment_id: UUID, student_id: int) -> int:
        """Count a student's previous submissions for an assignment."""

    async def has_student(self, student_id: int) -> bool:
        """Check whether a student has submitted any solutions."""


@dataclass(frozen=True)
# A transaction exposes one repository for each independently keyed collection.
# pylint: disable-next=too-many-instance-attributes
class Repositories:
    """Repositories bound to the same transaction."""

    users: UserRepository
    courses: Repository[UUID, Course]
    enrollments: EnrollmentRepository
    assignments: Repository[UUID, Assignment]
    submissions: SubmissionRepository
    scores: Repository[UUID, int]
    reviews: Repository[UUID, Review]
    idempotency: Repository[IdempotencyKey, IdempotencyRecord]
    outbox: Repository[UUID, SubmissionAccepted]
    grading_events: Repository[UUID, GradeEvent]


class UnitOfWork(Protocol):
    """Group repository changes and publish them together."""

    @property
    def repositories(self) -> Repositories:
        """Get the repositories for the active transaction."""

    async def __aenter__(self) -> "UnitOfWork":
        """Open an isolated transaction."""

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Finish the transaction and release its resources."""

    async def commit(self) -> None:
        """Mark the current changes for publication on successful exit."""


# pylint: disable-next=too-few-public-methods
class UnitOfWorkFactory(Protocol):
    """Create a transaction with the intended access mode."""

    def __call__(self, *, write: bool = False) -> UnitOfWork:
        """Request write access before reading data used to make changes."""


# The use case only needs scoring; closing the client belongs to its adapter.
# pylint: disable-next=too-few-public-methods
class Grader(Protocol):
    """External scoring operation needed by the grading scenario."""

    async def evaluate(self, content: str, *, submission_id: UUID | None = None) -> int:
        """Return the automatic score for the solution."""
