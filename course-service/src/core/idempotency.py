"""Idempotency support for POST operations."""

import hashlib
import json
from dataclasses import dataclass
from typing import Annotated, TypeVar
from uuid import UUID

from fastapi import Depends, Header, HTTPException, Request
from pydantic import BaseModel

from src.core.storage import IdempotencyRecord, MemoryStorage

T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True)
class IdempotencyRequest:
    """Request information used to scope its idempotency key."""

    path: str
    key: UUID

    def cache_key(self, user_id: int) -> tuple[int, str, UUID]:
        """Return the cache key for this user and endpoint."""
        return user_id, self.path, self.key


def get_idempotency_request(
    request: Request, key: Annotated[UUID, Header(alias="Idempotency-Key")]
) -> IdempotencyRequest:
    """Read the required request idempotency header."""
    return IdempotencyRequest(request.url.path, key)


IdempotencyDep = Annotated[IdempotencyRequest, Depends(get_idempotency_request)]


def _fingerprint(body: BaseModel | None) -> str:
    """Calculate a stable hash of the request body."""

    data = body.model_dump(mode="json", exclude_unset=True) if body is not None else {}

    payload = json.dumps(
        data,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")

    return hashlib.sha256(payload).hexdigest()


def get_idempotent(
    storage: MemoryStorage,
    idempotency: IdempotencyRequest,
    user_id: int,
    body: BaseModel | None,
    result_type: type[T],
) -> T | None:
    """Return a previously saved response, if any."""

    cache_key = idempotency.cache_key(user_id)
    record = storage.idempotency.get(cache_key)

    if record is None:
        return None

    if record.fingerprint != _fingerprint(body):
        raise HTTPException(
            status_code=409,
            detail="Idempotency-Key reused with different request",
        )

    if not isinstance(record.result, result_type):
        raise HTTPException(
            status_code=500,
            detail="Invalid cached response",
        )

    return record.result


def save_idempotent(
    storage: MemoryStorage,
    idempotency: IdempotencyRequest,
    user_id: int,
    body: BaseModel | None,
    result: BaseModel,
) -> None:
    """Save the result of a successful POST request."""

    cache_key = idempotency.cache_key(user_id)

    storage.idempotency[cache_key] = IdempotencyRecord(
        fingerprint=_fingerprint(body),
        result=result,
    )
