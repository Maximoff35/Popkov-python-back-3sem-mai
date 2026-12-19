"""ORM mappings for the course service."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    UniqueConstraint,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.ext.asyncio import AsyncAttrs
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator


# TypeDecorator inherits SQLAlchemy internals and its literal hooks are optional.
# pylint: disable-next=too-many-ancestors,abstract-method
class UTCDateTime(TypeDecorator[datetime]):
    """Normalize timestamps to UTC and restore timezone data lost by SQLite."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(
        self, value: datetime | None, dialect: Dialect
    ) -> datetime | None:
        """Reject naive timestamps and convert aware values to UTC."""
        del dialect
        if value is None:
            return None
        if value.utcoffset() is None:
            raise ValueError("Unknown timezone")
        return value.astimezone(UTC)

    def process_result_value(
        self, value: datetime | None, dialect: Dialect
    ) -> datetime | None:
        """Restore UTC on timestamps returned without an offset."""
        del dialect
        if value is None:
            return None
        if value.utcoffset() is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


# These declarative mappings describe columns and relationships.
# pylint: disable=too-few-public-methods
class Base(AsyncAttrs, DeclarativeBase):
    """Share metadata and async attribute access across all mapped classes."""


class UserModel(Base):
    """A user account with its teaching assignments and enrollments."""

    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str] = mapped_column(String(256), nullable=False)
    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    courses: Mapped[list["CourseModel"]] = relationship(
        "CourseModel", back_populates="professor"
    )
    enrolled_courses: Mapped[list["CourseModel"]] = relationship(
        "CourseModel", secondary="enrollments", back_populates="students", viewonly=True
    )


class CourseModel(Base):
    """A course taught by one professor and open to multiple students."""

    __tablename__ = "courses"
    id: Mapped[UUID] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str] = mapped_column(String(2048), nullable=False)
    professor_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    professor: Mapped[UserModel] = relationship(UserModel, back_populates="courses")
    assignments: Mapped[list["AssignmentModel"]] = relationship(
        "AssignmentModel", back_populates="course"
    )
    students: Mapped[list[UserModel]] = relationship(
        "UserModel",
        secondary="enrollments",
        back_populates="enrolled_courses",
        viewonly=True,
    )


class AssignmentModel(Base):
    """A task in a course with an optional deadline."""

    __tablename__ = "assignments"
    id: Mapped[UUID] = mapped_column(primary_key=True)
    course_id: Mapped[UUID] = mapped_column(ForeignKey("courses.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str] = mapped_column(String(4096), nullable=False)
    deadline: Mapped[datetime | None] = mapped_column(UTCDateTime())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    course: Mapped[CourseModel] = relationship(
        CourseModel, back_populates="assignments"
    )
    submissions: Mapped[list["SubmissionModel"]] = relationship(
        "SubmissionModel", back_populates="assignment"
    )


class EnrollmentModel(Base):
    """One unique student and course pair."""

    __tablename__ = "enrollments"
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    course_id: Mapped[UUID] = mapped_column(ForeignKey("courses.id"), primary_key=True)


class SubmissionModel(Base):
    """One of a student's three allowed attempts for an assignment."""

    __tablename__ = "submissions"
    __table_args__ = (
        UniqueConstraint("assignment_id", "student_id", "attempt_number"),
        CheckConstraint("attempt_number >= 1 AND attempt_number <= 3"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    assignment_id: Mapped[UUID] = mapped_column(
        ForeignKey("assignments.id"), nullable=False
    )
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    attempt_number: Mapped[int] = mapped_column(nullable=False)
    content: Mapped[str] = mapped_column(String(10000), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    submitted_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    assignment: Mapped[AssignmentModel] = relationship(
        AssignmentModel, back_populates="submissions"
    )
    review: Mapped["ReviewModel | None"] = relationship(back_populates="submission")


class ReviewModel(Base):
    """The instructor's review of a single submission."""

    __tablename__ = "reviews"
    __table_args__ = (
        UniqueConstraint("submission_id"),
        CheckConstraint("auto_score >= 0 AND auto_score <= 100"),
        CheckConstraint("final_score >= 0 AND final_score <= 100"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    submission_id: Mapped[UUID] = mapped_column(
        ForeignKey("submissions.id"), nullable=False
    )
    auto_score: Mapped[int | None]
    final_score: Mapped[int | None]
    comment: Mapped[str | None] = mapped_column(String(2048))
    professor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    submission: Mapped[SubmissionModel] = relationship(
        SubmissionModel, back_populates="review"
    )


class ScoreModel(Base):
    """The automatic grade available before the instructor's review."""

    __tablename__ = "scores"
    __table_args__ = (CheckConstraint("score >= 0 AND score <= 100"),)
    submission_id: Mapped[UUID] = mapped_column(
        ForeignKey("submissions.id"), primary_key=True
    )
    score: Mapped[int] = mapped_column(nullable=False)


class GradeEventModel(Base):
    """A received grading notification, keyed by its sender's event ID."""

    __tablename__ = "grading_events"
    __table_args__ = (CheckConstraint("score >= 0 AND score <= 100"),)
    id: Mapped[UUID] = mapped_column(primary_key=True)
    submission_id: Mapped[UUID] = mapped_column(
        ForeignKey("submissions.id"), nullable=False
    )
    score: Mapped[int] = mapped_column(nullable=False)


class OutboxModel(Base):
    """A submission awaiting acknowledgment by the grading worker."""

    __tablename__ = "outbox"
    attempts: Mapped[int] = mapped_column(server_default="0")
    lease_until: Mapped[datetime | None] = mapped_column(UTCDateTime())
    submission_id: Mapped[UUID] = mapped_column(
        ForeignKey("submissions.id"), primary_key=True
    )


class IdempotencyModel(Base):
    """A request fingerprint and response for replaying a POST."""

    __tablename__ = "idempotency"
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    scope: Mapped[str] = mapped_column(String(512), primary_key=True)
    key: Mapped[UUID] = mapped_column(primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    result_type: Mapped[str] = mapped_column(String(64), nullable=False)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class UserCounterModel(Base):
    """The last allocated user ID, retained even after deleting a user."""

    __tablename__ = "user_counter"
    id: Mapped[int] = mapped_column(primary_key=True)
    last_id: Mapped[int] = mapped_column(nullable=False)


# pylint: enable=too-few-public-methods
