"""Create one async engine per application and one session per unit of work."""

from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


def make_engine(url: str) -> AsyncEngine:
    """Create an async engine and enforce foreign keys on SQLite connections."""
    engine = create_async_engine(url)

    if engine.dialect.name != "sqlite":
        return engine

    @event.listens_for(engine.sync_engine, "connect")
    def enable_foreign_keys(connection: Any, _record: Any) -> None:
        """Enable referential integrity on each new SQLite connection."""
        connection.execute("PRAGMA foreign_keys=ON")

    return engine


def make_session_factory(
    engine: AsyncEngine,
) -> async_sessionmaker[AsyncSession]:
    """Build sessions that keep loaded attributes available after commit."""
    factory = async_sessionmaker(engine, expire_on_commit=False)
    return factory
