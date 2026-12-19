"""Application configuration."""

import functools
from typing import Annotated, Literal, final

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppSettings(BaseSettings):
    """Application settings."""

    title: str = "Course service title"
    description: str = "Course service description"
    summary: str = "Course service summary"

    host: str
    port: int
    log_level: str


class DatabaseSettings(BaseSettings):
    """The migration CLI only needs the database URL."""

    database_url: str
    model_config = SettingsConfigDict(
        extra="ignore", env_file=".env", env_file_encoding="utf-8"
    )


@final
class Settings(DatabaseSettings):
    """Course service settings."""

    app: AppSettings
    jwt_secret: str
    redis_url: str = "redis://127.0.0.1:6379/0"
    grading_backend: Literal["local", "celery"] = "local"
    celery_broker_url: str = "redis://127.0.0.1:6379/1"
    grading_queue: str = Field(default="course.grading", min_length=1)
    cache_enabled: bool = True
    course_cache_ttl: int = Field(default=60, gt=0)
    rate_limit_enabled: bool = True
    submission_rate_limit: int = Field(default=5, gt=0)
    submission_window_seconds: int = Field(default=60, gt=0)
    grader_url: str = "http://127.0.0.1:8899/grade"
    grader_timeout: float = Field(default=2.0, gt=0)
    grader_max_concurrency: int = Field(default=3, ge=1)
    grader_retries: int = Field(default=2, ge=0, le=10)
    grader_backoff: float = Field(default=0.1, ge=0, le=2)
    grader_breaker_threshold: int = Field(default=3, ge=1)
    grader_breaker_cooldown: float = Field(default=10.0, gt=0)
    webhook_secret: Annotated[SecretStr, Field(min_length=32)] | None = None
    webhook_url: str = "http://127.0.0.1:8888/api/v1/webhooks/grader"
    webhook_tolerance: int = Field(default=300, gt=0)
    dev_bootstrap_admin: bool = False
    model_config = SettingsConfigDict(
        extra="allow",
        env_file=".env",
        env_nested_delimiter="__",
        env_file_encoding="utf-8",
    )


@functools.lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()  # type: ignore[call-arg]
