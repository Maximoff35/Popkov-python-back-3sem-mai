"""Shared path and list query parameters for the Course Service API."""

from dataclasses import dataclass
from typing import Annotated, TypeVar
from uuid import UUID

from fastapi import Depends, Path, Query

from src.schemas.models import Pagination

ResourceId = Annotated[UUID, Path(alias="id")]
UserId = Annotated[int, Path(alias="id", ge=1)]
T = TypeVar("T")


@dataclass(frozen=True)
class ListParameters:
    """The common pagination and sort options for a collection."""

    limit: Annotated[int, Query(ge=1, le=100)] = 10
    offset: Annotated[int, Query(ge=0)] = 0
    sort: Annotated[str | None, Query(pattern=r"^[a-z_]+:(asc|desc)$")] = None


ListDep = Annotated[ListParameters, Depends()]


def paginate(items: list[T], query: ListParameters) -> tuple[list[T], Pagination]:
    """Slice the sorted list and report the total before pagination."""
    return (
        items[query.offset : query.offset + query.limit],
        Pagination(offset=query.offset, limit=query.limit, total=len(items)),
    )
