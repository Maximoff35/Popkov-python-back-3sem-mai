"""FastAPI routes for courses."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Path, Query

from src.application import courses as use_cases
from src.schemas.models import (
    MAX_USER_ID,
    Course,
    CourseCreate,
    CoursePatch,
    Courses,
    CourseStatus,
    CourseStudents,
    CourseUpdate,
)
from src.web.api.parameters import ListDep, ResourceId
from src.web.dependencies import CourseCacheDep, IdempotencyDep, UnitOfWorkDep
from src.web.security import AdminDep, CurrentUserDep

router = APIRouter(prefix="/api/v1/courses", tags=["Courses"])

StudentId = Annotated[int, Path(ge=1, le=MAX_USER_ID)]


@router.get("", response_model=Courses)
async def get_courses(
    unit_of_work: UnitOfWorkDep,
    current_user: CurrentUserDep,
    query: ListDep,
    status: CourseStatus | None = None,
    professor_id: int | None = Query(default=None, ge=1, le=MAX_USER_ID),
) -> Courses:
    """Return accessible courses with filters and pagination."""
    return await use_cases.get_courses(
        unit_of_work, current_user, query, status, professor_id
    )


@router.post("", response_model=Course, status_code=201)
async def create_course(
    body: CourseCreate,
    unit_of_work: UnitOfWorkDep,
    admin: AdminDep,
    idempotency: IdempotencyDep,
) -> Course:
    """Create a course."""
    return await use_cases.create_course(body, unit_of_work, admin, idempotency)


@router.get("/{id}", response_model=Course)
async def get_course(
    course_id: ResourceId,
    unit_of_work: UnitOfWorkDep,
    current_user: CurrentUserDep,
    cache: CourseCacheDep,
) -> Course:
    """Return a course by ID."""
    return await use_cases.get_course(course_id, unit_of_work, current_user, cache)


@router.patch("/{id}", response_model=Course)
async def patch_course(
    course_id: ResourceId,
    body: CoursePatch,
    unit_of_work: UnitOfWorkDep,
    current_user: CurrentUserDep,
    cache: CourseCacheDep,
) -> Course:
    """Partially update a course."""
    return await use_cases.patch_course(
        course_id, body, unit_of_work, current_user, cache
    )


@router.put("/{id}", response_model=Course)
async def put_course(
    course_id: ResourceId,
    body: CourseUpdate,
    unit_of_work: UnitOfWorkDep,
    admin: AdminDep,
    cache: CourseCacheDep,
) -> Course:
    """Fully update a course."""
    return await use_cases.put_course(course_id, body, unit_of_work, admin, cache)


@router.delete("/{id}", status_code=204)
async def delete_course(
    course_id: ResourceId,
    unit_of_work: UnitOfWorkDep,
    admin: AdminDep,
    cache: CourseCacheDep,
) -> None:
    """Delete a course without dependent resources."""
    await use_cases.delete_course(course_id, unit_of_work, admin, cache)


@router.get("/{course_id}/students", response_model=CourseStudents)
async def get_course_students(
    course_id: UUID,
    unit_of_work: UnitOfWorkDep,
    current_user: CurrentUserDep,
) -> CourseStudents:
    """Return student IDs enrolled in a course."""
    return await use_cases.get_course_students(course_id, unit_of_work, current_user)


@router.post(
    "/{course_id}/students/{student_id}",
    response_model=CourseStudents,
    status_code=201,
)
async def enroll_student(
    course_id: UUID,
    student_id: StudentId,
    unit_of_work: UnitOfWorkDep,
    admin: AdminDep,
    idempotency: IdempotencyDep,
) -> CourseStudents:
    """Enroll a student in a course."""
    return await use_cases.enroll_student(
        course_id, student_id, unit_of_work, admin, idempotency
    )


@router.delete("/{course_id}/students/{student_id}", status_code=204)
async def remove_student(
    course_id: UUID,
    student_id: StudentId,
    unit_of_work: UnitOfWorkDep,
    admin: AdminDep,
) -> None:
    """Remove a student from a course."""
    await use_cases.remove_student(course_id, student_id, unit_of_work, admin)
