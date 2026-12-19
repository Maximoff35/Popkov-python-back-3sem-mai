"""Business rules for courses use cases."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

from src.application.access import (
    can_view_course,
    find_course,
    require_admin,
    require_course_access,
    require_course_professor,
    validate_professor,
)
from src.application.errors import Conflict, InvalidInput, ResourceNotFound
from src.application.idempotency import (
    IdempotencyRequest,
    get_idempotent,
    save_idempotent,
)
from src.application.ports import CourseCache, UnitOfWorkFactory
from src.application.queries import ListParameters, paginate
from src.schemas.models import (
    Course,
    CourseCreate,
    CoursePatch,
    Courses,
    CourseStatus,
    CourseStudents,
    CourseUpdate,
    User,
    UserRole,
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def get_courses(
    unit_of_work: UnitOfWorkFactory,
    current_user: User,
    query: ListParameters,
    status: CourseStatus | None = None,
    professor_id: int | None = None,
) -> Courses:
    """Return accessible courses with filters and pagination."""

    async with unit_of_work() as transaction:
        repositories = transaction.repositories
        enrolled = None
        if current_user.role == UserRole.STUDENT:
            enrolled = await repositories.enrollments.course_ids_for_student(
                current_user.id
            )
        courses = [
            course
            for course in await repositories.courses.list()
            if await can_view_course(repositories, course, current_user, enrolled)
        ]

    if status is not None:
        courses = [course for course in courses if course.status == status]

    if professor_id is not None:
        courses = [course for course in courses if course.professor_id == professor_id]

    courses.sort(key=lambda course: course.id)
    if query.sort is not None:
        field, direction = query.sort.split(":")

        allowed = {
            "title",
            "status",
            "professor_id",
            "created_at",
            "updated_at",
        }

        if field not in allowed:
            raise InvalidInput(f"Unsupported sort field: {field}")

        courses.sort(
            key=lambda course: getattr(course, field),
            reverse=direction == "desc",
        )
    else:
        courses.sort(key=lambda course: course.created_at, reverse=True)

    data, pagination = paginate(courses, query)
    return Courses(data=data, pagination=pagination)


async def create_course(
    body: CourseCreate,
    unit_of_work: UnitOfWorkFactory,
    admin: User,
    idempotency: IdempotencyRequest,
) -> Course:
    """Create a course."""
    require_admin(admin)
    async with unit_of_work(write=True) as transaction:
        repositories = transaction.repositories
        cached = await get_idempotent(
            repositories.idempotency, idempotency, admin.id, body, Course
        )
        if cached is not None:
            return cached
        await validate_professor(repositories, body.professor_id)

        now = _now()

        course = Course(
            id=uuid4(),
            title=body.title,
            description=body.description,
            professor_id=body.professor_id,
            status=body.status or CourseStatus.DRAFT,
            created_at=now,
            updated_at=now,
        )

        await repositories.courses.put(course.id, course)

        await save_idempotent(
            repositories.idempotency, idempotency, admin.id, body, course
        )

        await transaction.commit()
        return course


async def get_course(
    course_id: UUID,
    unit_of_work: UnitOfWorkFactory,
    current_user: User,
    cache: CourseCache,
) -> Course:
    """Return a course by ID."""

    async with unit_of_work() as transaction:
        repositories = transaction.repositories
        course = None
        if current_user.role != UserRole.PROFESSOR:
            course = await cache.get(course_id)
        if course is None:
            course = await find_course(repositories, course_id)
            await cache.put(course)
        await require_course_access(repositories, course, current_user)
        return course


async def patch_course(
    course_id: UUID,
    body: CoursePatch,
    unit_of_work: UnitOfWorkFactory,
    current_user: User,
    cache: CourseCache,
) -> Course:
    """Partially update a course."""

    changes = body.model_dump(exclude_unset=True)

    if not changes or any(value is None for value in changes.values()):
        raise InvalidInput("Invalid update")

    async with unit_of_work(write=True) as transaction:
        repositories = transaction.repositories
        course = await find_course(repositories, course_id)
        require_course_professor(course, current_user)

        updated = course.model_copy(update={**changes, "updated_at": _now()})

        await repositories.courses.put(course_id, updated)

        await transaction.commit()

    await cache.discard(course_id)
    return updated


async def put_course(
    course_id: UUID,
    body: CourseUpdate,
    unit_of_work: UnitOfWorkFactory,
    admin: User,
    cache: CourseCache,
) -> Course:
    """Fully update a course."""
    require_admin(admin)
    async with unit_of_work(write=True) as transaction:
        repositories = transaction.repositories
        course = await find_course(repositories, course_id)
        await validate_professor(repositories, body.professor_id)

        updated = Course(
            id=course.id,
            title=body.title,
            description=body.description,
            professor_id=body.professor_id,
            status=body.status,
            created_at=course.created_at,
            updated_at=_now(),
        )

        await repositories.courses.put(course_id, updated)

        await transaction.commit()
    await cache.discard(course_id)
    return updated


async def delete_course(
    course_id: UUID,
    unit_of_work: UnitOfWorkFactory,
    admin: User,
    cache: CourseCache,
) -> None:
    """Delete a course without dependent resources."""
    require_admin(admin)
    async with unit_of_work(write=True) as transaction:
        repositories = transaction.repositories
        await find_course(repositories, course_id)

        has_students = bool(await repositories.enrollments.members(course_id))

        has_assignments = any(
            assignment.course_id == course_id
            for assignment in await repositories.assignments.list()
        )

        if has_students or has_assignments:
            raise Conflict("Cannot delete a course with students or assignments")

        await repositories.courses.discard(course_id)
        await repositories.enrollments.discard_course(course_id)
        await transaction.commit()
    await cache.discard(course_id)


async def get_course_students(
    course_id: UUID,
    unit_of_work: UnitOfWorkFactory,
    current_user: User,
) -> CourseStudents:
    """Return student IDs enrolled in a course."""

    async with unit_of_work() as transaction:
        repositories = transaction.repositories
        course = await find_course(repositories, course_id)

        if current_user.role != UserRole.ADMIN:
            require_course_professor(course, current_user)

        students = sorted(await repositories.enrollments.members(course_id))

        return CourseStudents(
            course_id=course_id,
            students_ids=students,
        )


async def enroll_student(
    course_id: UUID,
    student_id: int,
    unit_of_work: UnitOfWorkFactory,
    admin: User,
    idempotency: IdempotencyRequest,
) -> CourseStudents:
    """Enroll a student in a course."""
    require_admin(admin)
    async with unit_of_work(write=True) as transaction:
        repositories = transaction.repositories
        cached = await get_idempotent(
            repositories.idempotency, idempotency, admin.id, None, CourseStudents
        )
        if cached is not None:
            return cached

        await find_course(repositories, course_id)

        student = await repositories.users.get(student_id)

        if student is None:
            raise ResourceNotFound("Student not found")

        if student.role != UserRole.STUDENT:
            raise InvalidInput("The selected user is not a student")

        students = await repositories.enrollments.members(course_id)

        if student_id in students:
            raise Conflict("Student already enrolled")

        await repositories.enrollments.enroll(course_id, student_id)

        result = CourseStudents(
            course_id=course_id,
            students_ids=sorted(students | {student_id}),
        )

        await save_idempotent(
            repositories.idempotency, idempotency, admin.id, None, result
        )

        await transaction.commit()
        return result


async def remove_student(
    course_id: UUID,
    student_id: int,
    unit_of_work: UnitOfWorkFactory,
    admin: User,
) -> None:
    """Remove a student from a course."""
    require_admin(admin)
    async with unit_of_work(write=True) as transaction:
        repositories = transaction.repositories
        await find_course(repositories, course_id)

        students = await repositories.enrollments.members(course_id)

        if student_id not in students:
            raise ResourceNotFound("Student is not enrolled")

        await repositories.enrollments.withdraw(course_id, student_id)
        await transaction.commit()
