"""Replay support scoped to a user and operation."""

import hashlib
import json
from dataclasses import dataclass
from typing import TypeVar
from uuid import UUID

from pydantic import BaseModel

from src.application.errors import Conflict, InconsistentState
from src.application.ports import IdempotencyKey, IdempotencyRecord, Repository

T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True)
class IdempotencyRequest:
    """An operation scope and a key supplied by its caller."""

    scope: str
    key: UUID

    def cache_key(self, user_id: int) -> IdempotencyKey:
        """Scope replays to the same user and operation."""
        return user_id, self.scope, self.key


def _fingerprint(body: BaseModel | None) -> str:
    data = body.model_dump(mode="json", exclude_unset=True) if body is not None else {}
    payload = json.dumps(
        data, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


async def get_idempotent(
    repository: Repository[IdempotencyKey, IdempotencyRecord],
    idempotency: IdempotencyRequest,
    user_id: int,
    body: BaseModel | None,
    result_type: type[T],
) -> T | None:
    """Return a stored response if the original input matches."""
    record = await repository.get(idempotency.cache_key(user_id))
    if record is None:
        return None
    if record.fingerprint != _fingerprint(body):
        raise Conflict("Idempotency-Key reused with different request")
    if not isinstance(record.result, result_type):
        raise InconsistentState("Invalid cached response")
    return record.result


async def save_idempotent(
    repository: Repository[IdempotencyKey, IdempotencyRecord],
    idempotency: IdempotencyRequest,
    user_id: int,
    body: BaseModel | None,
    result: BaseModel,
) -> None:
    """Stage a successful response as part of the current transaction."""
    await repository.put(
        idempotency.cache_key(user_id), IdempotencyRecord(_fingerprint(body), result)
    )
