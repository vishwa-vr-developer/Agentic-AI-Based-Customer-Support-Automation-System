"""Frontend settings.

Values come from environment variables, Streamlit secrets or the root ``.env``, in that
order. Only the names below are read: the database URL, API keys and signing key in the
same file belong to the backend and are never loaded here.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import streamlit as st
from dotenv import dotenv_values

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
UPLOAD_TYPES = ("pdf", "docx", "txt", "md", "csv")


@dataclass(frozen=True)
class Settings:
    api_url: str = "http://127.0.0.1:8000"
    timeout: float = 20.0
    chat_timeout: float = 130.0  # above the backend's CHAT_TIMEOUT_SECONDS
    upload_timeout: float = 180.0  # uploads are processed before the reply
    upload_types: tuple[str, ...] = UPLOAD_TYPES  # usability only: the backend decides
    max_upload_mb: int = 10


def _secrets() -> Mapping[str, object]:
    try:
        return st.secrets if st.secrets.load_if_toml_exists() else {}
    except Exception:  # an unreadable secrets file must not stop the app
        return {}


def _number(value: str | None, default: float) -> float:
    try:
        number = float(value) if value else default
    except ValueError:
        return default
    return number if number > 0 else default


def load_settings(env: Mapping[str, str] | None = None, env_file: Path | None = ENV_FILE) -> Settings:
    env = os.environ if env is None else env
    file = dotenv_values(env_file) if env_file and env_file.exists() else {}
    secrets = _secrets()

    def value(name: str) -> str | None:
        found = env.get(name) or secrets.get(name) or file.get(name)
        return str(found).strip() if found else None

    default = Settings()
    url = (value("BACKEND_API_URL") or default.api_url).rstrip("/")
    if not url.startswith(("http://", "https://")):
        url = default.api_url
    types = tuple(
        t.strip().lower().lstrip(".")
        for t in (value("UPLOAD_ALLOWED_TYPES") or "").split(",") if t.strip()
    )
    return Settings(
        api_url=url,
        timeout=_number(value("API_TIMEOUT_SECONDS"), default.timeout),
        chat_timeout=_number(value("API_CHAT_TIMEOUT_SECONDS"), default.chat_timeout),
        upload_timeout=_number(value("API_UPLOAD_TIMEOUT_SECONDS"), default.upload_timeout),
        upload_types=types or default.upload_types,
        max_upload_mb=int(_number(value("RAG_MAX_FILE_MB"), default.max_upload_mb)),
    )
