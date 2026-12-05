"""User API endpoints."""

from datetime import datetime, timezone

from fastapi import (
    APIRouter,
    HTTPException,
    status,
)

from src.core.idempotency import IdempotencyDep, get_idempotent, save_idempotent
from src.core.security import AdminDep, CurrentUserDep
from src.core.storage import StorageDep
from src.schemas.models import (
    User,
    UserCreate,
    UserRole,
    Users,
    UserUpdate,
)
from src.web.api.parameters import ListDep, UserId, paginate

router = APIRouter(prefix="/api/v1/users", tags=["Users"])


@router.get("", response_model=Users)
async def get_users(
    storage: StorageDep,
    _admin: AdminDep,
    query: ListDep,
    role: UserRole | None = None,
) -> Users:
    """Return users with filtering, sorting and pagination."""
    async with storage.lock:
        users = list(storage.users.values())

    if role is not None:
        users = [user for user in users if user.role == role]

    users.sort(key=lambda user: user.id)
    if query.sort is not None:
        field, direction = query.sort.split(":")
        allowed = {"id", "full_name", "email", "role", "created_at"}

        if field not in allowed:
            raise HTTPException(
                status_code=422,
                detail=f"Unsupported sort field: {field}",
            )

        users.sort(
            key=lambda user: getattr(user, field),
            reverse=direction == "desc",
        )
    else:
        users.sort(key=lambda user: user.created_at, reverse=True)

    data, pagination = paginate(users, query)
    return Users(data=data, pagination=pagination)


@router.post("", response_model=User, status_code=201)
async def create_user(
    storage: StorageDep,
    admin: AdminDep,
    body: UserCreate,
    idempotency: IdempotencyDep,
) -> User:
    """Create a user."""
    async with storage.lock:
        cached = get_idempotent(storage, idempotency, admin.id, body, User)
        if cached is not None:
            return cached

        if any(
            user.email.lower() == body.email.lower() for user in storage.users.values()
        ):
            raise HTTPException(
                status_code=409,
                detail="Email already exists",
            )

        user = User(
            id=storage.next_user_id,
            full_name=body.full_name,
            email=body.email,
            role=body.role,
            created_at=datetime.now(timezone.utc),
        )

        storage.users[user.id] = user
        storage.next_user_id += 1

        save_idempotent(storage, idempotency, admin.id, body, user)

        return user


@router.get("/{id}", response_model=User)
async def get_user(
    user_id: UserId,
    storage: StorageDep,
    current_user: CurrentUserDep,
) -> User:
    """Return a user by ID."""
    async with storage.lock:
        user = storage.users.get(user_id)

    if user is None:
        raise HTTPException(status_code=404, detail="User not found")

    if current_user.role != UserRole.ADMIN and current_user.id != user_id:
        raise HTTPException(
            status_code=403,
            detail="Access denied",
        )

    return user


@router.patch("/{id}", response_model=User)
async def update_user(
    user_id: UserId,
    body: UserUpdate,
    storage: StorageDep,
    current_user: CurrentUserDep,
) -> User:
    """Partially update a user."""
    changes = body.model_dump(exclude_unset=True)

    if current_user.role != UserRole.ADMIN and current_user.id != user_id:
        raise HTTPException(
            status_code=403,
            detail="Access denied",
        )

    if "role" in changes and current_user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=403,
            detail="Only administrators can change roles",
        )

    if not changes or any(value is None for value in changes.values()):
        raise HTTPException(status_code=422, detail="Invalid update")

    async with storage.lock:
        user = storage.users.get(user_id)

        if user is None:
            raise HTTPException(status_code=404, detail="User not found")

        if "email" in changes and any(
            other.id != user_id and other.email.lower() == changes["email"].lower()
            for other in storage.users.values()
        ):
            raise HTTPException(
                status_code=409,
                detail="Email already exists",
            )

        updated = user.model_copy(update=changes)
        storage.users[user_id] = updated

        return updated


@router.delete("/{id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(user_id: UserId, storage: StorageDep, admin: AdminDep) -> None:
    """Delete a user."""
    if user_id == admin.id:
        raise HTTPException(
            status_code=409,
            detail="Cannot delete your own administrator account",
        )

    async with storage.lock:
        if any(
            submission.student_id == user_id
            for submission in storage.submissions.values()
        ):
            raise HTTPException(
                status_code=409,
                detail="User has existing submissions",
            )

        if user_id not in storage.users:
            raise HTTPException(status_code=404, detail="User not found")

        if any(
            course.professor_id == user_id for course in storage.courses.values()
        ) or any(user_id in students for students in storage.course_students.values()):
            raise HTTPException(
                status_code=409,
                detail="User is associated with a course",
            )

        del storage.users[user_id]
