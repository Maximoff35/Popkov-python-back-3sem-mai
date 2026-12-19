"""Use disposable databases and test credentials, including during app import."""

import os
from secrets import token_hex

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from src.core.config import get_settings
from src.web.app import create_app
from src.web.routers import service_router


def pytest_configure():
    """Allow collecting tests in a clean checkout without a developer's .env."""
    os.environ.update(
        APP__HOST="127.0.0.1",
        APP__PORT="8888",
        APP__LOG_LEVEL="info",
        JWT_SECRET=token_hex(32),
        DATABASE_URL="sqlite+aiosqlite:///:memory:",
        DEV_BOOTSTRAP_ADMIN="false",
        CACHE_ENABLED="false",
        RATE_LIMIT_ENABLED="false",
        GRADING_BACKEND="local",
    )
    get_settings.cache_clear()


@pytest.fixture
def migrated_db(tmp_path, monkeypatch):
    """Exercise the production migrations on a new SQLite file per test."""
    url = f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    try:
        command.upgrade(Config("alembic.ini"), "head")
        yield url
    finally:
        get_settings.cache_clear()


@pytest.fixture
def settings():
    return get_settings()


@pytest.fixture
def app(settings):
    routers = (service_router,)
    return create_app(settings, routers)


@pytest.fixture
def app_client(app):
    return TestClient(app)
