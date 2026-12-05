"""Course API endpoints."""

from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Path, Query

from src.core.idempotency import IdempotencyDep, get_idempotent, save_idempotent
from src.core.security import AdminDep, CurrentUserDep
from src.core.storage import MemoryStorage, StorageDep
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
from src.web.api.parameters import ListDep, ResourceId, paginate

router = APIRouter(prefix="/api/v1/courses", tags=["Courses"])

StudentId = Annotated[int, Path(ge=1)]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _get_course(storage: MemoryStorage, course_id: UUID) -> Course:
    course = storage.courses.get(course_id)

    if course is None:
        raise HTTPException(404, "Course not found")

    return course


def _can_view_course(
    storage: MemoryStorage,
    course: Course,
    user: User,
) -> bool:
    if user.role == UserRole.ADMIN:
        return True

    if user.role == UserRole.PROFESSOR:
        return course.professor_id == user.id

    return user.id in storage.course_students.get(course.id, set())


def _require_course_access(
    storage: MemoryStorage,
    course: Course,
    user: User,
) -> None:
    if not _can_view_course(storage, course, user):
        raise HTTPException(403, "Access denied")


def _require_course_professor(course: Course, user: User) -> None:
    if user.role != UserRole.PROFESSOR or course.professor_id != user.id:
        raise HTTPException(403, "Only the assigned professor can modify this course")


def _validate_professor(storage: MemoryStorage, professor_id: int) -> None:
    professor = storage.users.get(professor_id)

    if professor is None:
        raise HTTPException(404, "Professor not found")

    if professor.role != UserRole.PROFESSOR:
        raise HTTPException(422, "The selected user is not a professor")


@router.get("", response_model=Courses)
async def get_courses(
    storage: StorageDep,
    current_user: CurrentUserDep,
    query: ListDep,
    status: CourseStatus | None = None,
    professor_id: int | None = Query(default=None, ge=1),
) -> Courses:
    """Return accessible courses with filters and pagination."""

    async with storage.lock:
        courses = [
            course
            for course in storage.courses.values()
            if _can_view_course(storage, course, current_user)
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
            raise HTTPException(422, f"Unsupported sort field: {field}")

        courses.sort(
            key=lambda course: getattr(course, field),
            reverse=direction == "desc",
        )
    else:
        courses.sort(key=lambda course: course.created_at, reverse=True)

    data, pagination = paginate(courses, query)
    return Courses(data=data, pagination=pagination)


@router.post("", response_model=Course, status_code=201)
async def create_course(
    body: CourseCreate,
    storage: StorageDep,
    admin: AdminDep,
    idempotency: IdempotencyDep,
) -> Course:
    """Create a course."""

    async with storage.lock:
        cached = get_idempotent(storage, idempotency, admin.id, body, Course)
        if cached is not None:
            return cached
        _validate_professor(storage, body.professor_id)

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

        storage.courses[course.id] = course
        storage.course_students[course.id] = set()

        save_idempotent(storage, idempotency, admin.id, body, course)

        return course


@router.get("/{id}", response_model=Course)
async def get_course(
    course_id: ResourceId,
    storage: StorageDep,
    current_user: CurrentUserDep,
) -> Course:
    """Return a course by ID."""

    async with storage.lock:
        course = _get_course(storage, course_id)
        _require_course_access(storage, course, current_user)
        return course


@router.patch("/{id}", response_model=Course)
async def patch_course(
    course_id: ResourceId,
    body: CoursePatch,
    storage: StorageDep,
    current_user: CurrentUserDep,
) -> Course:
    """Partially update a course."""

    changes = body.model_dump(exclude_unset=True)

    if not changes or any(value is None for value in changes.values()):
        raise HTTPException(422, "Invalid update")

    async with storage.lock:
        course = _get_course(storage, course_id)
        _require_course_professor(course, current_user)

        updated = course.model_copy(update={**changes, "updated_at": _now()})

        storage.courses[course_id] = updated
        return updated


@router.put("/{id}", response_model=Course)
async def put_course(
    course_id: ResourceId,
    body: CourseUpdate,
    storage: StorageDep,
    _admin: AdminDep,
) -> Course:
    """Fully update a course."""

    async with storage.lock:
        course = _get_course(storage, course_id)
        _validate_professor(storage, body.professor_id)

        updated = Course(
            id=course.id,
            title=body.title,
            description=body.description,
            professor_id=body.professor_id,
            status=body.status,
            created_at=course.created_at,
            updated_at=_now(),
        )

        storage.courses[course_id] = updated
        return updated


@router.delete("/{id}", status_code=204)
async def delete_course(
    course_id: ResourceId,
    storage: StorageDep,
    _admin: AdminDep,
) -> None:
    """Delete a course without dependent resources."""

    async with storage.lock:
        _get_course(storage, course_id)

        has_students = bool(storage.course_students.get(course_id))

        has_assignments = any(
            assignment.course_id == course_id
            for assignment in storage.assignments.values()
        )

        if has_students or has_assignments:
            raise HTTPException(
                409,
                "Cannot delete a course with students or assignments",
            )

        del storage.courses[course_id]
        storage.course_students.pop(course_id, None)


@router.get("/{course_id}/students", response_model=CourseStudents)
async def get_course_students(
    course_id: UUID,
    storage: StorageDep,
    current_user: CurrentUserDep,
) -> CourseStudents:
    """Return student IDs enrolled in a course."""

    async with storage.lock:
        course = _get_course(storage, course_id)

        if current_user.role != UserRole.ADMIN:
            _require_course_professor(course, current_user)

        students = sorted(storage.course_students.get(course_id, set()))

        return CourseStudents(
            course_id=course_id,
            students_ids=students,
        )


@router.post(
    "/{course_id}/students/{student_id}",
    response_model=CourseStudents,
    status_code=201,
)
async def enroll_student(
    course_id: UUID,
    student_id: StudentId,
    storage: StorageDep,
    admin: AdminDep,
    idempotency: IdempotencyDep,
) -> CourseStudents:
    """Enroll a student in a course."""

    async with storage.lock:
        cached = get_idempotent(storage, idempotency, admin.id, None, CourseStudents)
        if cached is not None:
            return cached

        _get_course(storage, course_id)

        student = storage.users.get(student_id)

        if student is None:
            raise HTTPException(404, "Student not found")

        if student.role != UserRole.STUDENT:
            raise HTTPException(422, "The selected user is not a student")

        students = storage.course_students.setdefault(course_id, set())

        if student_id in students:
            raise HTTPException(409, "Student already enrolled")

        students.add(student_id)

        result = CourseStudents(
            course_id=course_id,
            students_ids=sorted(students),
        )

        save_idempotent(storage, idempotency, admin.id, None, result)

        return result


@router.delete("/{course_id}/students/{student_id}", status_code=204)
async def remove_student(
    course_id: UUID,
    student_id: StudentId,
    storage: StorageDep,
    _admin: AdminDep,
) -> None:
    """Remove a student from a course."""

    async with storage.lock:
        _get_course(storage, course_id)

        students = storage.course_students.get(course_id, set())

        if student_id not in students:
            raise HTTPException(404, "Student is not enrolled")

        students.remove(student_id)
