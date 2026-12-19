"""Compare the old per-course access check with the batched student query."""

from datetime import UTC, datetime
from functools import partial
from uuid import uuid4

import pytest
from sqlalchemy import event

from src.application.access import can_view_course
from src.application.courses import get_courses
from src.application.queries import ListParameters
from src.infrastructure.database.models import Base
from src.infrastructure.database.session import make_engine, make_session_factory
from src.infrastructure.database.uow import SqlUnitOfWork
from src.infrastructure.memory import MemoryStorage
from src.schemas.models import Course, CourseStatus, User, UserRole


async def seed_courses(factory, count):
    """Two instructors teach different courses. The student takes every other one."""
    now = datetime.now(UTC)
    courses = []
    async with factory(write=True) as transaction:
        repos = transaction.repositories
        users = []
        for role in (UserRole.PROFESSOR, UserRole.PROFESSOR, UserRole.STUDENT):
            user_id = await repos.users.next_id()
            user = User(
                id=user_id,
                full_name=f"Test user {user_id}",
                email=f"user{user_id}@example.com",
                role=role,
                created_at=now,
            )
            await repos.users.put(user_id, user)
            users.append(user)
        professor, colleague, student = users
        for index in range(count):
            course = Course(
                id=uuid4(),
                title=f"Python development {index:02d}",
                description=(
                    "Practice asynchronous SQLAlchemy queries for student course lists."
                ),
                professor_id=professor.id if index < count // 2 else colleague.id,
                status=CourseStatus.PUBLISHED,
                created_at=now,
                updated_at=now,
            )
            await repos.courses.put(course.id, course)
            if index % 2 == 0:
                await repos.enrollments.enroll(course.id, student.id)
            courses.append(course)
        await transaction.commit()
    return professor, student, courses


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [4, 12])
async def test_student_course_query_count(count):
    engine = make_engine("sqlite+aiosqlite:///:memory:")
    factory = partial(SqlUnitOfWork, make_session_factory(engine))
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        _, student, courses = await seed_courses(factory, count)
        selects = 0

        @event.listens_for(engine.sync_engine, "before_cursor_execute")
        def count_selects(_conn, _cursor, statement, _params, _context, _many):
            nonlocal selects
            if statement.lstrip().upper().startswith("SELECT"):
                selects += 1

        # Original implementation: one SELECT for courses, then one per course.
        async with factory() as transaction:
            repos = transaction.repositories
            naive = [
                course
                for course in await repos.courses.list()
                if await can_view_course(repos, course, student)
            ]
        before = selects
        selects = 0
        result = await get_courses(factory, student, ListParameters(sort="title:asc"))
        print(f"N={count} courses, SELECTs before={before}, after={selects}")

        assert before == count + 1
        assert selects == 2
        assert result.data == sorted(naive, key=lambda course: course.title)
        assert result.data == courses[::2]
        assert result.pagination.total == len(naive)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_course_visibility_in_memory():
    factory = MemoryStorage().transaction
    professor, student, courses = await seed_courses(factory, 4)
    admin = professor.model_copy(update={"role": UserRole.ADMIN})
    query = ListParameters(sort="title:asc")
    assert (await get_courses(factory, admin, query)).data == courses
    assert (await get_courses(factory, professor, query)).data == courses[:2]
    assert (await get_courses(factory, student, query)).data == courses[::2]
