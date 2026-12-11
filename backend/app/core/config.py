"""API settings (environment variables / root ``.env``).

Database, Gemini, RAG, workflow and business-rule settings stay in their own modules;
only what the HTTP layer needs is here.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.core.exceptions import ConfigurationError
from app.database.config import PROJECT_ROOT

MIN_SECRET_CHARS = 32
SUPPORTED_UPLOAD_TYPES = ("pdf", "docx", "txt", "md", "csv")


class ApiSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_env: str = "development"
    backend_host: str = "127.0.0.1"
    backend_port: int = Field(default=8000, ge=1, le=65535)

    # authentication
    secret_key: SecretStr = SecretStr("")
    jwt_algorithm: Literal["HS256", "HS384", "HS512"] = "HS256"
    jwt_issuer: str = "agentic-support-api"
    access_token_expire_minutes: int = Field(default=30, ge=1, le=1440)

    # HTTP
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)
    # Accepted Host headers, comma-separated (blank = any; the reverse proxy also checks).
    trusted_hosts: Annotated[list[str], NoDecode] = Field(default_factory=list)
    debug: bool = False  # refused in production
    api_docs_enabled: bool | None = None  # None = on, except when APP_ENV=production
    max_request_bytes: int = Field(default=65_536, ge=1_024, le=10_000_000)  # uploads excluded
    chat_timeout_seconds: float = Field(default=120, gt=0, le=900)
    # Chat turns running at once; further ones wait. A turn spends most of its time waiting
    # for the model, so this is higher than the CPU count.
    chat_max_concurrency: int = Field(default=40, ge=1, le=500)

    # uploads (the size limit is RAG_MAX_FILE_MB)
    upload_allowed_types: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: list(SUPPORTED_UPLOAD_TYPES)
    )

    # logging
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["json", "text"] = "json"

    # rate limits (per process, requests per minute)
    rate_limit_enabled: bool = True
    rate_limit_login_per_minute: int = Field(default=10, ge=1)
    rate_limit_chat_per_minute: int = Field(default=20, ge=1)
    rate_limit_write_per_minute: int = Field(default=30, ge=1)
    rate_limit_upload_per_minute: int = Field(default=10, ge=1)

    @field_validator("cors_origins", "trusted_hosts", "upload_allowed_types", mode="before")
    @classmethod
    def _comma_separated(cls, value: object) -> object:
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value

    @field_validator("api_docs_enabled", mode="before")
    @classmethod
    def _blank_is_none(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @field_validator("upload_allowed_types")
    @classmethod
    def _known_types(cls, value: list[str]) -> list[str]:
        types = [v.lower().lstrip(".") for v in value]
        unknown = sorted(set(types) - set(SUPPORTED_UPLOAD_TYPES))
        if unknown or not types:
            raise ValueError(f"UPLOAD_ALLOWED_TYPES must be a subset of {', '.join(SUPPORTED_UPLOAD_TYPES)}")
        return types

    @model_validator(mode="after")
    def _safe_for_production(self) -> ApiSettings:
        if self.is_production and "*" in self.cors_origins:
            raise ValueError("CORS_ORIGINS must list explicit origins in production")
        return self

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() == "production"

    @property
    def docs_enabled(self) -> bool:
        return not self.is_production if self.api_docs_enabled is None else self.api_docs_enabled

    def require_secret(self) -> str:
        """The JWT signing key. There is deliberately no default."""
        secret = self.secret_key.get_secret_value().strip()
        if len(secret) < MIN_SECRET_CHARS:
            raise ConfigurationError(
                f"SECRET_KEY must be set to at least {MIN_SECRET_CHARS} characters. Generate one with: "
                'python -c "import secrets; print(secrets.token_urlsafe(64))"'
            )
        return secret


@lru_cache
def get_api_settings() -> ApiSettings:
    return ApiSettings()
