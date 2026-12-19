"""Shared validation for HTTP path and list query parameters."""

from typing import Annotated
from uuid import UUID

from fastapi import Depends, Path, Query

from src.application.queries import ListParameters
from src.schemas.models import MAX_USER_ID

ResourceId = Annotated[UUID, Path(alias="id")]
UserId = Annotated[int, Path(alias="id", ge=1, le=MAX_USER_ID)]


def get_list_parameters(
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
    offset: Annotated[int, Query(ge=0)] = 0,
    sort: Annotated[str | None, Query(pattern=r"^[a-z_]+:(asc|desc)$")] = None,
) -> ListParameters:
    """Build the transport-independent query after FastAPI validates it."""
    return ListParameters(limit, offset, sort)


ListDep = Annotated[ListParameters, Depends(get_list_parameters)]
