"""Pydantic models for the Course Service API."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Optional
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
)

MAX_USER_ID = 2**63 - 1
PositiveId = Annotated[int, Field(ge=1, le=MAX_USER_ID)]
NonNegativeCount = Annotated[int, Field(ge=0)]
PageLimit = Annotated[int, Field(ge=1, le=100)]
AttemptNumber = Annotated[int, Field(ge=1, le=3)]
Score = Annotated[int, Field(strict=True, ge=0, le=100)]


class CourseStatus(StrEnum):
    """Publication and lifecycle states of a course."""

    DRAFT = "DRAFT"
    PUBLISHED = "PUBLISHED"
    COMPLETED = "COMPLETED"
    ARCHIVED = "ARCHIVED"


class Course(BaseModel):
    """Course data returned by the API."""

    model_config = ConfigDict(
        extra="forbid",
    )
    id: UUID
    title: Annotated[str, StringConstraints(min_length=16, max_length=256)]
    description: Annotated[str, StringConstraints(min_length=64, max_length=2048)]
    professor_id: PositiveId
    status: CourseStatus
    created_at: AwareDatetime
    updated_at: AwareDatetime


class CourseCreate(BaseModel):
    """Fields accepted when creating a course."""

    model_config = ConfigDict(
        extra="forbid",
    )
    title: Annotated[str, StringConstraints(min_length=16, max_length=256)]
    description: Annotated[str, StringConstraints(min_length=64, max_length=2048)]
    professor_id: PositiveId
    status: Optional[CourseStatus] = None


class CourseUpdate(BaseModel):
    """Fields required when replacing a course."""

    model_config = ConfigDict(
        extra="forbid",
    )
    title: Annotated[str, StringConstraints(min_length=16, max_length=256)]
    description: Annotated[str, StringConstraints(min_length=64, max_length=2048)]
    professor_id: PositiveId
    status: CourseStatus


class CoursePatch(BaseModel):
    """Editable course fields for a partial update."""

    model_config = ConfigDict(
        extra="forbid",
    )
    title: Optional[
        Annotated[str, StringConstraints(min_length=16, max_length=256)]
    ] = None
    description: Optional[
        Annotated[str, StringConstraints(min_length=64, max_length=2048)]
    ] = None
    status: Optional[CourseStatus] = None


class CourseStudents(BaseModel):
    """Identifiers of students enrolled in a course."""

    model_config = ConfigDict(
        extra="forbid",
    )
    course_id: UUID
    students_ids: list[PositiveId]


class Pagination(BaseModel):
    """Pagination information for a list response."""

    model_config = ConfigDict(
        extra="forbid",
    )
    offset: NonNegativeCount
    limit: PageLimit
    total: NonNegativeCount


class Courses(BaseModel):
    """A page of courses."""

    model_config = ConfigDict(
        extra="forbid",
    )
    data: list[Course]
    pagination: Pagination


class Error1(BaseModel):
    """Details of a request or service error."""

    model_config = ConfigDict(
        extra="forbid",
    )
    code: str
    message: str
    status: int
    path: str
    request_id: UUID


class Error(BaseModel):
    """The envelope returned for an API error."""

    model_config = ConfigDict(
        extra="forbid",
    )
    error: Error1


class UserRole(StrEnum):
    """Roles accepted by the API and JWT claims."""

    ADMIN = "admin"
    PROFESSOR = "professor"
    STUDENT = "student"


class User(BaseModel):
    """User data returned by the API."""

    model_config = ConfigDict(
        extra="forbid",
    )
    id: PositiveId
    full_name: Annotated[str, StringConstraints(min_length=1, max_length=256)]
    email: EmailStr
    role: UserRole
    created_at: AwareDatetime


class UserCreate(BaseModel):
    """Fields accepted when creating a user."""

    model_config = ConfigDict(
        extra="forbid",
    )
    full_name: Annotated[str, StringConstraints(min_length=1, max_length=256)]
    email: EmailStr
    role: UserRole


class UserUpdate(BaseModel):
    """Editable user fields for a partial update."""

    model_config = ConfigDict(
        extra="forbid",
    )
    full_name: Optional[
        Annotated[str, StringConstraints(min_length=1, max_length=256)]
    ] = None
    email: Optional[EmailStr] = None
    role: Optional[UserRole] = None


class Users(BaseModel):
    """A page of users."""

    model_config = ConfigDict(
        extra="forbid",
    )
    data: list[User]
    pagination: Pagination


def _validate_deadline(value: datetime) -> datetime:
    """Check that the database can represent this instant in UTC."""
    try:
        value.astimezone(UTC)
    except OverflowError as exc:
        raise ValueError("Deadline is out of range in UTC") from exc
    return value


Deadline = Annotated[AwareDatetime, AfterValidator(_validate_deadline)]


class Assignment(BaseModel):
    """Assignment data returned by the API."""

    model_config = ConfigDict(
        extra="forbid",
    )
    id: UUID
    course_id: UUID
    title: Annotated[str, StringConstraints(min_length=1, max_length=256)]
    description: Annotated[str, StringConstraints(min_length=1, max_length=4096)]
    deadline: Optional[Deadline] = None
    created_at: AwareDatetime
    updated_at: AwareDatetime


class AssignmentCreate(BaseModel):
    """Fields accepted when creating an assignment."""

    model_config = ConfigDict(
        extra="forbid",
    )
    title: Annotated[str, StringConstraints(min_length=1, max_length=256)]
    description: Annotated[str, StringConstraints(min_length=1, max_length=4096)]
    deadline: Optional[Deadline] = None


class AssignmentPatch(BaseModel):
    """Editable assignment fields for a partial update."""

    model_config = ConfigDict(
        extra="forbid",
    )
    title: Optional[Annotated[str, StringConstraints(min_length=1, max_length=256)]] = (
        None
    )
    description: Optional[
        Annotated[str, StringConstraints(min_length=1, max_length=4096)]
    ] = None
    deadline: Optional[Deadline] = None


class SubmissionStatus(StrEnum):
    """States of a submitted solution and its automatic grading."""

    SUBMITTED = "SUBMITTED"
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class Submission(BaseModel):
    """A student's submitted solution and its current status."""

    model_config = ConfigDict(
        extra="forbid",
    )
    id: UUID
    assignment_id: UUID
    student_id: PositiveId
    attempt_number: AttemptNumber
    content: Annotated[str, StringConstraints(min_length=1, max_length=10000)]
    status: SubmissionStatus
    submitted_at: AwareDatetime


class SubmissionCreate(BaseModel):
    """The solution content accepted when submitting an assignment."""

    model_config = ConfigDict(
        extra="forbid",
    )
    content: Annotated[str, StringConstraints(min_length=1, max_length=10000)]


class GradeEvent(BaseModel):
    """A grading notification identified independently of its submission."""

    model_config = ConfigDict(extra="forbid")
    id: UUID
    submission_id: UUID
    score: int = Field(strict=True, ge=0, le=100)


class Review(BaseModel):
    """Automatic and final grades with instructor feedback."""

    model_config = ConfigDict(
        extra="forbid",
    )
    id: UUID
    submission_id: UUID
    auto_score: Optional[Score] = None
    final_score: Optional[Score] = None
    comment: Optional[Annotated[str, StringConstraints(max_length=2048)]] = None
    professor_id: Optional[PositiveId] = None
    reviewed_at: Optional[AwareDatetime] = None


class ReviewCreate(BaseModel):
    """Fields accepted when creating a final review."""

    model_config = ConfigDict(
        extra="forbid",
    )
    final_score: Score
    comment: Optional[Annotated[str, StringConstraints(max_length=2048)]] = None


class ReviewPatch(BaseModel):
    """Editable review fields for a partial update."""

    model_config = ConfigDict(
        extra="forbid",
    )
    final_score: Optional[Score] = None
    comment: Optional[Annotated[str, StringConstraints(max_length=2048)]] = None


class Assignments(BaseModel):
    """A page of assignments."""

    model_config = ConfigDict(
        extra="forbid",
    )
    data: list[Assignment]
    pagination: Pagination


class Submissions(BaseModel):
    """A page of submitted solutions."""

    model_config = ConfigDict(
        extra="forbid",
    )
    data: list[Submission]
    pagination: Pagination
