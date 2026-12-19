"""Rehearse both directions only on the disposable database from the fixture."""

import asyncio
import sqlite3
from contextlib import closing
from uuid import uuid4

import pytest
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


def test_grading_events_preserve_existing_submissions(tmp_path, monkeypatch):
    """Upgrade a populated lab 5 database, roll back lab 6, then reapply it."""
    path = tmp_path / "lab5.db"
    url = f"sqlite+aiosqlite:///{path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    config = Config("alembic.ini")
    command.upgrade(config, "0001")
    assert asyncio.run(seed(url))
    submission_id = uuid4().hex
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute(
            "INSERT INTO submissions (id, assignment_id, student_id, attempt_number, "
            "content, status, submitted_at) "
            "SELECT ?, id, 3, 1, 'Solution', 'SUBMITTED', CURRENT_TIMESTAMP "
            "FROM assignments",
            (submission_id,),
        )
        original = db.execute("SELECT * FROM submissions").fetchall()
        assert len(original) == 1

    def check_revision(version):
        with closing(sqlite3.connect(path)) as db:
            revision = db.execute("SELECT version_num FROM alembic_version").fetchone()
            assert revision == (version,)
            assert db.execute("SELECT * FROM submissions").fetchall() == original
            assert db.execute("PRAGMA foreign_key_check").fetchall() == []
            columns = db.execute("PRAGMA table_info(grading_events)").fetchall()
            assert bool(columns) == (version == "0002")

    check_revision("0001")
    command.upgrade(config, "0002")
    check_revision("0002")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        insert = (
            "INSERT INTO grading_events (id, submission_id, score) VALUES (?, ?, ?)"
        )
        event_id = uuid4().hex
        db.execute(insert, (event_id, submission_id, 0))
        db.execute(insert, (uuid4().hex, submission_id, 100))
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            db.execute(insert, (event_id, submission_id, 0))
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            db.execute(insert, (uuid4().hex, submission_id, 101))
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            db.execute(insert, (uuid4().hex, uuid4().hex, 10))
    command.downgrade(config, "0001")
    check_revision("0001")
    command.upgrade(config, "0002")
    check_revision("0002")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT INTO outbox (submission_id) VALUES (?)", (submission_id,))
    command.upgrade(config, "head")
    command.check(config)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute(
            "SELECT submission_id, attempts, lease_until FROM outbox"
        ).fetchall() == [(submission_id, 0, None)]
    command.downgrade(config, "0002")
    check_revision("0002")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT * FROM outbox").fetchall() == [(submission_id,)]
