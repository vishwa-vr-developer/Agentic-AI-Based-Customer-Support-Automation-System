"""Database configuration loaded from environment variables / the root ``.env`` file."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

from app.core.exceptions import ConfigurationError

# backend/app/database/config.py -> repository root
PROJECT_ROOT: Path = Path(__file__).resolve().parents[3]

REQUIRED_DRIVER = "postgresql+psycopg"

# pgvector can index at most 2000 dimensions of the ``vector`` type with HNSW/IVFFlat.
MAX_INDEXABLE_DIMENSION = 2000

# Dimension used for the document_chunks.embedding column. Gemini embedding models
# return 3072 dimensions by default but support truncation (Matryoshka) through
# ``output_dimensionality``; 768 is one of Google's recommended sizes and fits the
# pgvector index limit. Phase 3 must request exactly this dimension.
DEFAULT_EMBEDDING_DIMENSION = 768


def _validate_url(value: SecretStr | None, field: str) -> SecretStr | None:
    if value is None or not value.get_secret_value().strip():
        return None
    raw = value.get_secret_value().strip()
    try:
        url = make_url(raw)
    except ArgumentError as exc:
        # Do not echo the value: it may contain a password.
        raise ValueError(f"{field} is not a valid SQLAlchemy URL") from exc
    if url.drivername != REQUIRED_DRIVER:
        raise ValueError(f"{field} must use the '{REQUIRED_DRIVER}://' scheme (psycopg 3)")
    if not url.database:
        raise ValueError(f"{field} must include a database name")
    return SecretStr(raw)


class DatabaseSettings(BaseSettings):
    """Settings for the PostgreSQL connection, pooling and vector dimension."""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Optional at import time so that importing the models never needs a .env file.
    # ``resolve_database_url`` raises a clear error when it is actually needed.
    database_url: SecretStr | None = None
    test_database_url: SecretStr | None = None

    # Alternative to DATABASE_URL (containers): the parts, so a password needs no escaping.
    db_host: str | None = None
    db_port: int = Field(default=5432, ge=1, le=65535)
    db_name: str | None = None
    db_user: str | None = None
    db_password: SecretStr | None = None

    db_pool_size: int = Field(default=5, ge=1, le=100)
    db_max_overflow: int = Field(default=10, ge=0, le=100)
    db_pool_timeout: int = Field(default=30, ge=1)
    db_pool_recycle: int = Field(default=1800, ge=-1)
    db_connect_timeout: int = Field(default=10, ge=1)
    db_echo: bool = False

    embedding_dimension: int = Field(
        default=DEFAULT_EMBEDDING_DIMENSION, ge=1, le=MAX_INDEXABLE_DIMENSION
    )

    app_env: str = "development"

    @field_validator("database_url", mode="after")
    @classmethod
    def _check_database_url(cls, value: SecretStr | None) -> SecretStr | None:
        return _validate_url(value, "DATABASE_URL")

    @field_validator("test_database_url", mode="after")
    @classmethod
    def _check_test_database_url(cls, value: SecretStr | None) -> SecretStr | None:
        return _validate_url(value, "TEST_DATABASE_URL")

    @model_validator(mode="after")
    def _url_from_parts(self) -> DatabaseSettings:
        password = self.db_password.get_secret_value() if self.db_password else ""
        if self.database_url is None and self.db_host and self.db_name and self.db_user and password:
            url = URL.create(
                REQUIRED_DRIVER, username=self.db_user, password=password,
                host=self.db_host, port=self.db_port, database=self.db_name,
            )
            self.database_url = SecretStr(url.render_as_string(hide_password=False))
        return self


@lru_cache
def get_database_settings() -> DatabaseSettings:
    """Return the cached settings object (call ``cache_clear()`` in tests to reload)."""
    return DatabaseSettings()


def resolve_database_url(settings: DatabaseSettings | None = None, *, testing: bool = False) -> str:
    """Return the connection URL for the development (default) or testing database.

    Raises:
        ConfigurationError: if the relevant URL is not configured, or if the testing
            URL points at the same database as the development URL.
    """
    cfg = settings or get_database_settings()
    if testing:
        if cfg.test_database_url is None:
            raise ConfigurationError("TEST_DATABASE_URL is not set; see .env.example")
        test_url = cfg.test_database_url.get_secret_value()
        if cfg.database_url is not None:
            dev, tst = make_url(cfg.database_url.get_secret_value()), make_url(test_url)
            if (dev.host, dev.port, dev.database) == (tst.host, tst.port, tst.database):
                raise ConfigurationError(
                    "TEST_DATABASE_URL must not point at the same database as DATABASE_URL"
                )
        return test_url
    if cfg.database_url is None:
        raise ConfigurationError("DATABASE_URL is not set; copy .env.example to .env and fill it in")
    return cfg.database_url.get_secret_value()
