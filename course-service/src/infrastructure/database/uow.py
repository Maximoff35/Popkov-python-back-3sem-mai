"""One SQL transaction and one session for every application operation."""

from sqlite3 import SQLITE_BUSY, SQLITE_LOCKED
from types import TracebackType
from typing import Self

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm.exc import StaleDataError

from src.application.errors import Conflict
from src.application.ports import Repositories
from src.infrastructure.database import repositories as db


def _repositories(session: AsyncSession) -> Repositories:
    return Repositories(
        users=db.UserRepository(session),
        courses=db.CourseRepository(session),
        assignments=db.AssignmentRepository(session),
        enrollments=db.EnrollmentRepository(session),
        submissions=db.SubmissionRepository(session),
        scores=db.ScoreRepository(session),
        reviews=db.ReviewRepository(session),
        idempotency=db.IdempotencyRepository(session),
        outbox=db.OutboxRepository(session),
        grading_events=db.GradeEventRepository(session),
    )


def _check_conflict(error: BaseException | None) -> None:
    """Translate database conflicts raised during a query, flush or commit."""
    if isinstance(error, (IntegrityError, StaleDataError)):
        raise Conflict("Operation conflicts with stored data") from error
    if isinstance(error, OperationalError):
        code = getattr(error.orig, "sqlite_errorcode", None)
        if code in (SQLITE_BUSY, SQLITE_LOCKED):
            raise Conflict("Database is busy, retry the operation") from error


class SqlUnitOfWork:
    """Publish a requested commit only on a successful context exit."""

    def __init__(
        self, session_factory: async_sessionmaker[AsyncSession], *, write: bool = False
    ) -> None:
        self._session_factory = session_factory
        self._write = write
        self._session: AsyncSession | None = None
        self._repositories: Repositories | None = None
        self._commit_requested = False

    @property
    def repositories(self) -> Repositories:
        """Only expose the repositories while their transaction is active."""
        if self._repositories is None:
            raise RuntimeError("The unit of work is closed")
        return self._repositories

    async def __aenter__(self) -> Self:
        if self._session is not None:
            raise RuntimeError("The unit of work is already open")

        session = self._session_factory()
        try:
            # A writer must reserve its turn before reading the attempt count.
            if session.get_bind().dialect.name == "sqlite":
                statement = "BEGIN IMMEDIATE" if self._write else "BEGIN"
                await session.execute(text(statement))
            else:
                await session.begin()
            self._repositories = _repositories(session)
        except BaseException as error:
            await session.close()
            _check_conflict(error)
            raise

        self._session = session
        self._commit_requested = False
        return self

    async def commit(self) -> None:
        """Keep rollback possible until the caller leaves the block."""
        if self._session is None:
            raise RuntimeError("The unit of work is closed")
        self._commit_requested = True

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        session = self._session
        if session is None:
            raise RuntimeError("The unit of work is closed")
        try:
            if exc_type is None and self._commit_requested:
                await session.commit()
            else:
                await session.rollback()
                _check_conflict(exc)
        except SQLAlchemyError as error:
            await session.rollback()
            _check_conflict(error)
            raise
        finally:
            self._session = None
            self._repositories = None
            self._commit_requested = False
            await session.close()
