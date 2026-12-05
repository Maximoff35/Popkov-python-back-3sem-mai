"""JWT authentication and authorization."""

from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt.exceptions import InvalidTokenError

from src.core.config import get_settings
from src.core.storage import StorageDep
from src.schemas.models import User, UserRole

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
    storage: StorageDep,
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

        if user_id < 1:
            raise ValueError("Invalid user ID")

    except (InvalidTokenError, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    async with storage.lock:
        user = storage.users.get(user_id)

    if user is None or user.role != token_role:
        raise HTTPException(
            status_code=401,
            detail="User not found or role changed",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return user


async def require_admin(
    user: Annotated[User, Depends(get_current_user)],
) -> User:
    """Require administrator permissions."""

    if user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator permissions required",
        )

    return user


CurrentUserDep = Annotated[User, Depends(get_current_user)]
AdminDep = Annotated[User, Depends(require_admin)]
