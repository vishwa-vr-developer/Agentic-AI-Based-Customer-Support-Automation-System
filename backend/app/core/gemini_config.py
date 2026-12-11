"""Gemini configuration (environment variables / root ``.env``).

Model names live only in configuration. The embedding *dimension* is deliberately not
here: its single source of truth is ``DatabaseSettings.embedding_dimension``, which also
defines the pgvector column.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.exceptions import ConfigurationError
from app.database.config import PROJECT_ROOT


class GeminiSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    gemini_api_key: SecretStr | None = None
    gemini_model: str = ""
    gemini_embedding_model: str = ""
    # Only sent to models that still accept sampling parameters (see supports_sampling_parameters).
    gemini_temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    gemini_max_output_tokens: int = Field(default=2048, ge=1, le=65536)
    gemini_timeout: int = Field(default=60, ge=10, le=600)  # seconds
    gemini_max_retries: int = Field(default=3, ge=0, le=10)  # retries after the first attempt
    gemini_thinking_level: Literal["minimal", "low", "medium", "high"] | None = None

    @field_validator("gemini_thinking_level", mode="before")
    @classmethod
    def _blank_is_none(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower() or None
        return value

    @field_validator("gemini_model", "gemini_embedding_model", mode="after")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    def require_api_key(self) -> str:
        key = self.gemini_api_key.get_secret_value().strip() if self.gemini_api_key else ""
        if not key:
            raise ConfigurationError("GEMINI_API_KEY is not set; add it to .env")
        return key

    def require_model(self) -> str:
        if not self.gemini_model:
            raise ConfigurationError("GEMINI_MODEL is not set; add it to .env")
        return self.gemini_model

    def require_embedding_model(self) -> str:
        if not self.gemini_embedding_model:
            raise ConfigurationError("GEMINI_EMBEDDING_MODEL is not set; add it to .env")
        return self.gemini_embedding_model


@lru_cache
def get_gemini_settings() -> GeminiSettings:
    return GeminiSettings()


def model_version(model: str) -> tuple[int, int] | None:
    """``models/gemini-3.8-flash`` -> ``(3, 8)``; None if the name has no version."""
    match = re.match(r"^(?:models/)?gemini-(\d+)(?:\.(\d+))?(?:-|$)", model)
    return (int(match.group(1)), int(match.group(2) or 0)) if match else None


def supports_sampling_parameters(model: str) -> bool:
    """Whether ``temperature`` should be sent.

    Google deprecated temperature/top_p/top_k for Gemini 3.5 Flash-Lite, 3.6 Flash and
    newer: they are ignored today and will be rejected by later releases.
    """
    version = model_version(model)
    return version is not None and version < (3, 5)


def supports_thinking_level(model: str) -> bool:
    """``thinking_level`` exists from Gemini 3 on; older models reject it."""
    version = model_version(model)
    return version is not None and version >= (3, 0)
