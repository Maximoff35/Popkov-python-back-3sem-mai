"""Rehearse both directions only on the disposable database from the fixture."""

import asyncio
import sqlite3
from contextlib import closing

from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url

from scripts.seed_demo import seed
from src.infrastructure.database.models import Base


def test_upgrade_downgrade_and_seed(migrated_db):
    config = Config("alembic.ini")
    path = make_url(migrated_db).database
    expected = set(Base.metadata.tables)

    def tables():
        with closing(sqlite3.connect(path)) as db:
            names = db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            return {name for (name,) in names} - {"alembic_version"}

    assert tables() == expected
    command.check(config)
    print(f"head: {len(expected)} application tables")
    assert asyncio.run(seed(migrated_db))
    assert not asyncio.run(seed(migrated_db))
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT count(*) FROM users").fetchone() == (3,)
        assert db.execute("SELECT student_id FROM enrollments").fetchone() == (3,)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    command.downgrade(config, "base")
    assert not tables()
    print("base: 0 application tables")
    command.upgrade(config, "head")
    assert tables() == expected
    print(f"head: {len(expected)} application tables")
