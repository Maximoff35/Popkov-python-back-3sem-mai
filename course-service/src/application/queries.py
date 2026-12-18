"""Collection query input and pagination shared by use cases."""

from dataclasses import dataclass
from typing import TypeVar

from src.schemas.models import Pagination

T = TypeVar("T")


@dataclass(frozen=True)
class ListParameters:
    """Pagination and sort options after transport-level validation."""

    limit: int = 10
    offset: int = 0
    sort: str | None = None


def paginate(items: list[T], query: ListParameters) -> tuple[list[T], Pagination]:
    """Slice the sorted list and report the total before pagination."""
    return (
        items[query.offset : query.offset + query.limit],
        Pagination(offset=query.offset, limit=query.limit, total=len(items)),
    )
