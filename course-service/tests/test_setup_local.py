"""Check local setup on a fresh checkout and an existing laptop."""

from dotenv import dotenv_values

from scripts.setup_local import configure


def test_new_settings_use_independent_secrets(tmp_path):
    path = tmp_path / ".env"
    configure(path)
    values = dotenv_values(path)
    assert values["DATABASE_URL"] == "sqlite+aiosqlite:///./course.db"
    assert values["REDIS_URL"] == "redis://127.0.0.1:6379/0"
    assert values["GRADING_BACKEND"] == "celery"
    assert values["CELERY_BROKER_URL"] == "redis://127.0.0.1:6379/1"
    assert values["CACHE_ENABLED"] == "true"
    assert values["COURSE_CACHE_TTL"] == "60"
    assert values["RATE_LIMIT_ENABLED"] == "true"
    assert values["SUBMISSION_RATE_LIMIT"] == "5"
    assert values["SUBMISSION_WINDOW_SECONDS"] == "60"
    assert len(values["JWT_SECRET"]) == len(values["WEBHOOK_SECRET"]) == 64
    assert values["JWT_SECRET"] != values["WEBHOOK_SECRET"]
    original = path.read_bytes()
    assert configure(path) == []
    assert path.read_bytes() == original


def test_setup_keeps_existing_values(tmp_path):
    path = tmp_path / ".env"
    original = b"# local\r\nAPP__PORT=7777\r\nexport jwt_secret='keep me'"
    path.write_bytes(original)
    assert "WEBHOOK_SECRET" in configure(path)
    assert path.read_bytes().startswith(original)
    values = dotenv_values(path)
    assert values["APP__PORT"] == "7777"
    assert values["jwt_secret"] == "keep me" and "JWT_SECRET" not in values
