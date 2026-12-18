"""FastAPI routes for users."""

from fastapi import APIRouter, status

from src.application import users as use_cases
from src.schemas.models import User, UserCreate, UserRole, Users, UserUpdate
from src.web.api.parameters import ListDep, UserId
from src.web.dependencies import IdempotencyDep, UnitOfWorkDep
from src.web.security import AdminDep, CurrentUserDep

router = APIRouter(prefix="/api/v1/users", tags=["Users"])


@router.get("", response_model=Users)
async def get_users(
    unit_of_work: UnitOfWorkDep,
    admin: AdminDep,
    query: ListDep,
    role: UserRole | None = None,
) -> Users:
    """Return users with filtering, sorting and pagination."""
    return await use_cases.get_users(unit_of_work, admin, query, role)


@router.post("", response_model=User, status_code=201)
async def create_user(
    unit_of_work: UnitOfWorkDep,
    admin: AdminDep,
    body: UserCreate,
    idempotency: IdempotencyDep,
) -> User:
    """Create a user."""
    return await use_cases.create_user(unit_of_work, admin, body, idempotency)


@router.get("/{id}", response_model=User)
async def get_user(
    user_id: UserId,
    unit_of_work: UnitOfWorkDep,
    current_user: CurrentUserDep,
) -> User:
    """Return a user by ID."""
    return await use_cases.get_user(user_id, unit_of_work, current_user)


@router.patch("/{id}", response_model=User)
async def update_user(
    user_id: UserId,
    body: UserUpdate,
    unit_of_work: UnitOfWorkDep,
    current_user: CurrentUserDep,
) -> User:
    """Partially update a user."""
    return await use_cases.update_user(user_id, body, unit_of_work, current_user)


@router.delete("/{id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    user_id: UserId, unit_of_work: UnitOfWorkDep, admin: AdminDep
) -> None:
    """Delete a user."""
    await use_cases.delete_user(user_id, unit_of_work, admin)
