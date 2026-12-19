"""JWT authentication and authorization."""

from typing import Annotated

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt.exceptions import InvalidTokenError

from src.application.access import require_admin
from src.core.config import get_settings
from src.schemas.models import MAX_USER_ID, User, UserRole
from src.web.dependencies import SubmissionLimiterDep, UnitOfWorkDep

bearer_scheme = HTTPBearer(
    scheme_name="bearerAuth",
    bearerFormat="JWT",
    auto_error=False,
)


CredentialsDep = Annotated[
    HTTPAuthorizationCredentials | None,
    Depends(bearer_scheme),
]


async def get_current_user(
    credentials: CredentialsDep,
    unit_of_work: UnitOfWorkDep,
) -> User:
    """Validate JWT and return the authenticated user."""

    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    settings = get_settings()

    try:
        payload = jwt.decode(
            credentials.credentials,
            settings.jwt_secret,
            algorithms=["HS256"],
            options={"require": ["sub", "role", "exp"]},
        )

        user_id = int(payload["sub"])
        token_role = UserRole(payload["role"])

        if not 1 <= user_id <= MAX_USER_ID:
            raise ValueError("Invalid user ID")

    except (InvalidTokenError, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    async with unit_of_work() as transaction:
        user = await transaction.repositories.users.get(user_id)

    if user is None or user.role != token_role:
        raise HTTPException(
            status_code=401,
            detail="User not found or role changed",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return user


CurrentUserDep = Annotated[User, Depends(get_current_user)]


async def require_submission_user(
    user: CurrentUserDep, limiter: SubmissionLimiterDep
) -> User:
    """Authenticate the user for a submission request."""
    count, retry_after = await limiter.hit(user.id)
    if count > limiter.limit:
        raise HTTPException(
            status_code=429,
            detail="Too many requests",
            headers={"Retry-After": str(retry_after)},
        )
    return user


SubmissionUserDep = Annotated[User, Depends(require_submission_user)]


async def require_admin_user(user: CurrentUserDep) -> User:
    """Apply the shared administrator policy before parsing the request body."""
    require_admin(user)
    return user


AdminDep = Annotated[User, Depends(require_admin_user)]
