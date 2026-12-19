"""Fill in missing local settings without printing or replacing secrets."""

from pathlib import Path
from secrets import token_hex

from dotenv import dotenv_values


def configure(path: Path) -> list[str]:
    """Append only absent settings to a new or existing development file."""
    defaults = {
        "APP__HOST": "127.0.0.1",
        "APP__PORT": "8888",
        "APP__LOG_LEVEL": "info",
        "DATABASE_URL": "sqlite+aiosqlite:///./course.db",
        "REDIS_URL": "redis://127.0.0.1:6379/0",
        "GRADING_BACKEND": "celery",
        "CELERY_BROKER_URL": "redis://127.0.0.1:6379/1",
        "CACHE_ENABLED": "true",
        "COURSE_CACHE_TTL": "60",
        "RATE_LIMIT_ENABLED": "true",
        "SUBMISSION_RATE_LIMIT": "5",
        "SUBMISSION_WINDOW_SECONDS": "60",
        "JWT_SECRET": token_hex(32),
        "WEBHOOK_SECRET": token_hex(32),
    }
    existing = {name.upper() for name in dotenv_values(path, interpolate=False)}
    missing = [name for name in defaults if name not in existing]
    if missing:
        with path.open("a", encoding="utf-8") as stream:
            if stream.tell():
                stream.write("\n")
            for name in missing:
                stream.write(f"{name}={defaults[name]}\n")
    return missing


if __name__ == "__main__":
    added = configure(Path(".env"))
    print("Added " + ", ".join(added) if added else "Local settings already present.")
