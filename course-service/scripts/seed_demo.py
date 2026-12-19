"""Populate a fresh, migrated local database for a classroom demonstration."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from src.core.config import DatabaseSettings
from src.infrastructure.database.session import make_engine, make_session_factory
from src.infrastructure.database.uow import SqlUnitOfWork
from src.schemas.models import Assignment, Course, CourseStatus, User, UserRole


async def seed(url: str) -> bool:
    """Create the example in a single transaction, skip existing users."""
    engine = make_engine(url)
    try:
        async with SqlUnitOfWork(make_session_factory(engine), write=True) as tx:
            repos = tx.repositories
            if await repos.users.list():
                return False
            now = datetime.now(UTC)
            actors = [
                (UserRole.ADMIN, "Администратор"),
                (UserRole.PROFESSOR, "Анна Петрова"),
                (UserRole.STUDENT, "Максим Иванов"),
            ]
            for expected_id, (role, name) in enumerate(actors, start=1):
                user_id = await repos.users.next_id()
                if user_id != expected_id:
                    raise RuntimeError("Demo requires an unused user counter")
                user = User(
                    id=user_id,
                    full_name=name,
                    email=f"{role.value}@example.com",
                    role=role,
                    created_at=now,
                )
                await repos.users.put(user.id, user)

            course = Course(
                id=uuid4(),
                title="Веб-разработка на Python",
                description=(
                    "Разработка асинхронного API на FastAPI с хранением данных "
                    "в SQLite и проверкой транзакций."
                ),
                professor_id=2,
                status=CourseStatus.PUBLISHED,
                created_at=now,
                updated_at=now,
            )
            await repos.courses.put(course.id, course)
            await repos.enrollments.enroll(course.id, 3)
            assignment = Assignment(
                id=uuid4(),
                course_id=course.id,
                title="Транзакции в SQLAlchemy",
                description="Покажите, как откатывается незавершённая транзакция.",
                deadline=now + timedelta(days=7),
                created_at=now,
                updated_at=now,
            )
            await repos.assignments.put(assignment.id, assignment)
            await tx.commit()
        return True
    finally:
        await engine.dispose()


if __name__ == "__main__":
    settings = DatabaseSettings()  # type: ignore[call-arg]
    if asyncio.run(seed(settings.database_url)):
        print("Created admin 1, professor 2, student 3, course and assignment.")
    else:
        print("Users already exist. Skipped demo data.")
