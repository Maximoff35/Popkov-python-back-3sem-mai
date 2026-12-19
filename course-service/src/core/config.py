"""Application configuration."""

import functools
from typing import final

from pydantic import Field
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
    grader_url: str = "http://127.0.0.1:8899/grade"
    grader_timeout: float = Field(default=2.0, gt=0)
    grader_max_concurrency: int = Field(default=3, ge=1)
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
