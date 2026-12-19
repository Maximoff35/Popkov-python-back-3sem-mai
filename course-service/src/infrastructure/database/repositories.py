"""SQLAlchemy persistence adapters sharing the current unit of work."""

from typing import Generic, TypeVar
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import delete, exists, func, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.application.ports import IdempotencyKey, IdempotencyRecord, SubmissionAccepted
from src.infrastructure.database.models import (
    AssignmentModel,
    Base,
    CourseModel,
    EnrollmentModel,
    GradeEventModel,
    IdempotencyModel,
    OutboxModel,
    ReviewModel,
    ScoreModel,
    SubmissionModel,
    UserCounterModel,
    UserModel,
)
from src.schemas.models import (
    Assignment,
    Course,
    CourseStudents,
    GradeEvent,
    Review,
    Submission,
    User,
)

K = TypeVar("K")
M = TypeVar("M", bound=Base)
S = TypeVar("S", bound=BaseModel)


# Only discard is common to all adapters. Raw ORM lookups stay private.
# pylint: disable-next=too-few-public-methods
class PrimaryKeyRepository(Generic[K, M]):
    """Look up and remove rows in the current transaction."""

    model: type[M]

    def __init__(self, session: AsyncSession):
        self._session = session

    async def _find(self, key: K) -> M | None:
        return await self._session.get(self.model, key)

    async def discard(self, key: K) -> None:
        """Flush the deletion immediately if the row exists."""
        current = await self._find(key)
        if current is not None:
            await self._session.delete(current)
            await self._session.flush()


class PydanticRepository(PrimaryKeyRepository[K, M], Generic[K, M, S]):
    """Map ORM rows to Pydantic schemas for the application layer."""

    schema: type[S]

    def _to_schema(self, current: M) -> S:
        return self.schema.model_validate(current, from_attributes=True)

    async def get(self, key: K) -> S | None:
        """Read one object by its repository key."""
        current = await self._find(key)
        if current is not None:
            return self._to_schema(current)
        return None

    async def list(self) -> list[S]:
        """Return all rows as validated application objects."""
        query = select(self.model)
        result = await self._session.scalars(query)
        return [self._to_schema(item) for item in result]

    async def put(self, key: K, value: S) -> None:
        """Insert or update a row after checking its ID."""
        data = value.model_dump()
        if data.pop("id", None) != key:
            raise ValueError("Invalid key")
        current = await self._find(key)
        if current is None:
            current = self.model(id=key, **data)
            self._session.add(current)
        else:
            for field, field_value in data.items():
                setattr(current, field, field_value)


class GradeEventRepository(PydanticRepository[UUID, GradeEventModel, GradeEvent]):
    """Look up received notifications by event ID to recognize redelivery."""

    model = GradeEventModel
    schema = GradeEvent


class ScoreRepository(PrimaryKeyRepository[UUID, ScoreModel]):
    """Store the automatic score for each submission."""

    model = ScoreModel

    async def get(self, key: UUID) -> int | None:
        """Return the score or None if grading has not produced one."""
        current = await self._find(key)
        if current is not None:
            return current.score
        return None

    async def list(self) -> list[int]:
        """Fetch only the numeric scores."""
        query = select(ScoreModel.score)
        result = await self._session.scalars(query)
        return list(result)

    async def put(self, key: UUID, value: int) -> None:
        """Record or replace a submission's automatic score."""
        current = await self._find(key)
        if current is None:
            current = ScoreModel(submission_id=key, score=value)
            self._session.add(current)
        else:
            current.score = value


class CourseRepository(PydanticRepository[UUID, CourseModel, Course]):
    """Store courses by course ID."""

    model = CourseModel
    schema = Course


class AssignmentRepository(PydanticRepository[UUID, AssignmentModel, Assignment]):
    """Store assignments by assignment ID."""

    model = AssignmentModel
    schema = Assignment


class SubmissionRepository(PydanticRepository[UUID, SubmissionModel, Submission]):
    """Store solutions and query attempts by assignment and student."""

    model = SubmissionModel
    schema = Submission

    async def for_assignment(self, assignment_id: UUID) -> list[Submission]:
        """Return all attempts for one assignment."""
        query = select(self.model).where(self.model.assignment_id == assignment_id)
        result = await self._session.scalars(query)
        return [self._to_schema(item) for item in result]

    async def count_attempts(self, assignment_id: UUID, student_id: int) -> int:
        """Count a student's attempts without loading their solutions."""
        # SQLAlchemy resolves SQL functions dynamically on func.
        # pylint: disable-next=not-callable
        query = select(func.count(self.model.id)).where(
            self.model.assignment_id == assignment_id,
            self.model.student_id == student_id,
        )
        return (await self._session.execute(query)).scalar_one()

    async def has_student(self, student_id: int) -> bool:
        """Check whether a student has submitted any solutions."""
        query = select(exists().where(self.model.student_id == student_id))
        return (await self._session.execute(query)).scalar_one()


class EnrollmentRepository(PrimaryKeyRepository[tuple[int, UUID], EnrollmentModel]):
    """Manage the many-to-many link between courses and students."""

    model = EnrollmentModel

    async def members(self, course_id: UUID) -> frozenset[int]:
        """Read the IDs of all students enrolled in a course."""
        query = select(self.model.student_id).where(self.model.course_id == course_id)
        result = await self._session.scalars(query)
        return frozenset(result)

    async def course_ids_for_student(self, student_id: int) -> frozenset[UUID]:
        """Fetch all memberships in one query for course filtering."""
        query = select(self.model.course_id).where(self.model.student_id == student_id)
        return frozenset(await self._session.scalars(query))

    async def has_student(self, student_id: int) -> bool:
        """Check whether a student belongs to any course."""
        query = select(exists().where(self.model.student_id == student_id))
        return (await self._session.execute(query)).scalar_one()

    async def enroll(self, course_id: UUID, student_id: int) -> None:
        """Add the membership if it does not already exist."""
        current = await self._find((student_id, course_id))
        if current is None:
            current = self.model(course_id=course_id, student_id=student_id)
            self._session.add(current)

    async def withdraw(self, course_id: UUID, student_id: int) -> None:
        """Remove one student's membership in a course."""
        await self.discard((student_id, course_id))

    async def discard_course(self, course_id: UUID) -> None:
        """Remove all enrollments for a course in one statement."""
        query = delete(self.model).where(self.model.course_id == course_id)
        await self._session.execute(query)


class OutboxRepository(PrimaryKeyRepository[UUID, OutboxModel]):
    """Store pending grading events in the submission transaction."""

    model = OutboxModel

    async def get(self, key: UUID) -> SubmissionAccepted | None:
        """Find a pending event by submission ID."""
        current = await self._find(key)
        if current is not None:
            return SubmissionAccepted(
                current.submission_id, current.attempts, current.lease_until
            )
        return None

    async def list(self) -> list[SubmissionAccepted]:
        """Load the events awaiting automatic grading."""
        query = select(self.model)
        result = await self._session.scalars(query)
        return [
            SubmissionAccepted(item.submission_id, item.attempts, item.lease_until)
            for item in result
        ]

    async def put(self, key: UUID, value: SubmissionAccepted) -> None:
        """Queue one grading event per submission."""
        if key != value.submission_id:
            raise ValueError("Invalid key")
        current = await self._find(key)
        if current is None:
            current = self.model(submission_id=key)
            self._session.add(current)
        current.attempts = value.attempts
        current.lease_until = value.lease_until


class ReviewRepository(PydanticRepository[UUID, ReviewModel, Review]):
    """Look up reviews by the unique submission ID."""

    model = ReviewModel
    schema = Review

    async def _find(self, key: UUID) -> ReviewModel | None:
        query = select(self.model).where(self.model.submission_id == key)
        return (await self._session.execute(query)).scalar_one_or_none()

    async def put(self, key: UUID, value: Review) -> None:
        """Create or update a review while preserving its identity."""
        if key != value.submission_id:
            raise ValueError("Invalid key")
        current = await self._find(key)
        if current is None:
            current = self.model(**value.model_dump())
            self._session.add(current)
        else:
            for field, field_value in value.model_dump(
                exclude={"id", "submission_id"}
            ).items():
                setattr(current, field, field_value)


class UserRepository(PydanticRepository[int, UserModel, User]):
    """Store users and allocate their numeric identifiers."""

    model = UserModel
    schema = User

    async def next_id(self) -> int:
        """Create or increment the counter in a single SQLite statement."""
        query = (
            insert(UserCounterModel)
            .values(id=1, last_id=1)
            .on_conflict_do_update(
                index_elements=[UserCounterModel.id],
                set_={"last_id": UserCounterModel.last_id + 1},
            )
            .returning(UserCounterModel.last_id)
        )
        return (await self._session.execute(query)).scalar_one()


class IdempotencyRepository(PrimaryKeyRepository[IdempotencyKey, IdempotencyModel]):
    """Cache a typed response for each user, operation and request key."""

    model = IdempotencyModel
    RESULT_TYPES: dict[str, type[BaseModel]] = {
        "User": User,
        "Course": Course,
        "Assignment": Assignment,
        "Submission": Submission,
        "Review": Review,
        "CourseStudents": CourseStudents,
    }

    def _to_record(self, current: IdempotencyModel) -> IdempotencyRecord:
        schema = self.RESULT_TYPES[current.result_type]
        result = schema.model_validate(current.result)
        return IdempotencyRecord(current.fingerprint, result)

    async def get(self, key: IdempotencyKey) -> IdempotencyRecord | None:
        """Recover the original response and request fingerprint."""
        current = await self._find(key)
        if current is not None:
            return self._to_record(current)
        return None

    async def list(self) -> list[IdempotencyRecord]:
        """Restore all cached responses with their original schema types."""
        query = select(self.model)
        result = await self._session.scalars(query)
        return [self._to_record(item) for item in result]

    async def put(self, key: IdempotencyKey, value: IdempotencyRecord) -> None:
        """Store the request fingerprint, response type and JSON data."""
        user_id, scope, request_key = key

        data = {
            "fingerprint": value.fingerprint,
            "result_type": type(value.result).__name__,
            "result": value.result.model_dump(mode="json"),
        }
        current = await self._find(key)
        if current is None:
            current = self.model(user_id=user_id, scope=scope, key=request_key, **data)
            self._session.add(current)
        else:
            for field, field_value in data.items():
                setattr(current, field, field_value)
