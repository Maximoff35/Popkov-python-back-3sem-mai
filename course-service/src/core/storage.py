"""In-memory storage for course service."""

import asyncio
from dataclasses import dataclass, field
from typing import Annotated, cast
from uuid import UUID

from fastapi import Depends, Request
from pydantic import BaseModel

from src.schemas.models import (
    Assignment,
    Course,
    Review,
    Submission,
    User,
)


@dataclass(frozen=True)
class IdempotencyRecord:
    """An accepted request fingerprint and its original response."""

    fingerprint: str
    result: BaseModel


@dataclass
# Keep the in-memory resource collections together under a single lock.
# pylint: disable-next=too-many-instance-attributes
class MemoryStorage:
    """Application data stored in memory."""

    users: dict[int, User] = field(default_factory=dict)
    courses: dict[UUID, Course] = field(default_factory=dict)
    course_students: dict[UUID, set[int]] = field(default_factory=dict)
    assignments: dict[UUID, Assignment] = field(default_factory=dict)
    submissions: dict[UUID, Submission] = field(default_factory=dict)
    submission_scores: dict[UUID, int] = field(default_factory=dict)
    reviews: dict[UUID, Review] = field(default_factory=dict)
    next_user_id: int = 1
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    idempotency: dict[tuple[int, str, UUID], IdempotencyRecord] = field(
        default_factory=dict
    )


def get_storage(request: Request) -> MemoryStorage:
    """Return application storage."""
    return cast(MemoryStorage, request.app.state.storage)


StorageDep = Annotated[MemoryStorage, Depends(get_storage)]
