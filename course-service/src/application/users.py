"""Business rules for users use cases."""

from datetime import datetime, timezone

from src.application.access import (
    require_admin,
)
from src.application.errors import (
    AccessDenied,
    Conflict,
    InvalidInput,
    ResourceNotFound,
)
from src.application.idempotency import (
    IdempotencyRequest,
    get_idempotent,
    save_idempotent,
)
from src.application.ports import Repositories, UnitOfWorkFactory
from src.application.queries import ListParameters, paginate
from src.schemas.models import User, UserCreate, UserRole, Users, UserUpdate


async def get_users(
    unit_of_work: UnitOfWorkFactory,
    admin: User,
    query: ListParameters,
    role: UserRole | None = None,
) -> Users:
    """Return users with filtering, sorting and pagination."""
    require_admin(admin)
    async with unit_of_work() as transaction:
        repositories = transaction.repositories
        users = await repositories.users.list()

    if role is not None:
        users = [user for user in users if user.role == role]

    users.sort(key=lambda user: user.id)
    if query.sort is not None:
        field, direction = query.sort.split(":")
        allowed = {"id", "full_name", "email", "role", "created_at"}

        if field not in allowed:
            raise InvalidInput(f"Unsupported sort field: {field}")

        users.sort(
            key=lambda user: getattr(user, field),
            reverse=direction == "desc",
        )
    else:
        users.sort(key=lambda user: user.created_at, reverse=True)

    data, pagination = paginate(users, query)
    return Users(data=data, pagination=pagination)


async def create_user(
    unit_of_work: UnitOfWorkFactory,
    admin: User,
    body: UserCreate,
    idempotency: IdempotencyRequest,
) -> User:
    """Create a user."""
    require_admin(admin)
    async with unit_of_work(write=True) as transaction:
        repositories = transaction.repositories
        cached = await get_idempotent(
            repositories.idempotency, idempotency, admin.id, body, User
        )
        if cached is not None:
            return cached

        if any(
            user.email.lower() == body.email.lower()
            for user in await repositories.users.list()
        ):
            raise Conflict("Email already exists")

        user = User(
            id=await repositories.users.next_id(),
            full_name=body.full_name,
            email=body.email,
            role=body.role,
            created_at=datetime.now(timezone.utc),
        )

        await repositories.users.put(user.id, user)

        await save_idempotent(
            repositories.idempotency, idempotency, admin.id, body, user
        )

        await transaction.commit()
        return user


async def get_user(
    user_id: int,
    unit_of_work: UnitOfWorkFactory,
    current_user: User,
) -> User:
    """Return a user by ID."""
    async with unit_of_work() as transaction:
        repositories = transaction.repositories
        user = await repositories.users.get(user_id)

    if user is None:
        raise ResourceNotFound("User not found")

    if current_user.role != UserRole.ADMIN and current_user.id != user_id:
        raise AccessDenied("Access denied")

    return user


async def _ensure_no_course_links(repositories: Repositories, user_id: int) -> None:
    """A teacher or student must leave their courses before changing roles."""
    if await repositories.enrollments.has_student(user_id) or any(
        course.professor_id == user_id for course in await repositories.courses.list()
    ):
        raise Conflict("User is associated with a course")


async def update_user(
    user_id: int,
    body: UserUpdate,
    unit_of_work: UnitOfWorkFactory,
    current_user: User,
) -> User:
    """Partially update a user."""
    changes = body.model_dump(exclude_unset=True)

    if current_user.role != UserRole.ADMIN and current_user.id != user_id:
        raise AccessDenied("Access denied")

    if "role" in changes and current_user.role != UserRole.ADMIN:
        raise AccessDenied("Only administrators can change roles")

    if not changes or any(value is None for value in changes.values()):
        raise InvalidInput("Invalid update")

    async with unit_of_work(write=True) as transaction:
        repositories = transaction.repositories
        user = await repositories.users.get(user_id)

        if user is None:
            raise ResourceNotFound("User not found")

        if "role" in changes and changes["role"] != user.role:
            if user.role == UserRole.ADMIN and not any(
                other.role == UserRole.ADMIN and other.id != user_id
                for other in await repositories.users.list()
            ):
                raise Conflict("Cannot demote the last administrator")
            await _ensure_no_course_links(repositories, user_id)

        if "email" in changes and any(
            other.id != user_id and other.email.lower() == changes["email"].lower()
            for other in await repositories.users.list()
        ):
            raise Conflict("Email already exists")

        updated = user.model_copy(update=changes)
        await repositories.users.put(user_id, updated)

        await transaction.commit()
        return updated


async def delete_user(
    user_id: int, unit_of_work: UnitOfWorkFactory, admin: User
) -> None:
    """Delete a user."""
    require_admin(admin)
    if user_id == admin.id:
        raise Conflict("Cannot delete your own administrator account")

    async with unit_of_work(write=True) as transaction:
        repositories = transaction.repositories
        if await repositories.submissions.has_student(user_id):
            raise Conflict("User has existing submissions")

        if await repositories.users.get(user_id) is None:
            raise ResourceNotFound("User not found")

        await _ensure_no_course_links(repositories, user_id)

        await repositories.users.discard(user_id)
        await transaction.commit()
