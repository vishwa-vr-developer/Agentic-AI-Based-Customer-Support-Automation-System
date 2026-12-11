"""Checks made once, before the API starts with ``APP_ENV=production``.

They refuse settings that are only acceptable on a developer's machine. Messages name
the setting and never contain its value.
"""

from __future__ import annotations

import logging

from sqlalchemy.engine import make_url

from app.core.config import ApiSettings
from app.core.exceptions import ConfigurationError
from app.core.gemini_config import GeminiSettings, get_gemini_settings
from app.database.config import DatabaseSettings, get_database_settings

logger = logging.getLogger(__name__)

MIN_PASSWORD_CHARS = 16
_PLACEHOLDERS = ("change-me", "changeme", "change_me", "replace-me", "your-", "example", "test-only")


def _placeholder(value: str) -> bool:
    return any(word in value.lower() for word in _PLACEHOLDERS) or len(set(value)) < 8


def production_problems(api: ApiSettings, database: DatabaseSettings) -> list[str]:
    problems = []
    if _placeholder(api.secret_key.get_secret_value()):
        problems.append("SECRET_KEY looks like a placeholder; generate a random one")
    if api.debug or database.db_echo:
        problems.append("DEBUG and DB_ECHO must be off")
    if api.log_level == "DEBUG":
        problems.append("LOG_LEVEL must not be DEBUG")
    if not api.rate_limit_enabled:
        problems.append("RATE_LIMIT_ENABLED must be on")

    if database.database_url is None:
        problems.append("the database is not configured (DATABASE_URL, or DB_HOST, DB_NAME, DB_USER, DB_PASSWORD)")
        return problems
    url = make_url(database.database_url.get_secret_value())
    password = url.password or ""
    if url.username == "postgres":
        problems.append("the application must not connect as the PostgreSQL superuser")
    if len(password) < MIN_PASSWORD_CHARS or _placeholder(password):
        problems.append(f"the database password must be random and at least {MIN_PASSWORD_CHARS} characters")
    if (url.database or "").endswith(("_test", "_perf")):
        problems.append("the database name belongs to testing")
    return problems


def check_production_settings(
    api: ApiSettings, database: DatabaseSettings | None = None, gemini: GeminiSettings | None = None
) -> None:
    """Raises:
        ConfigurationError: listing every unsafe or missing setting.
    """
    problems = production_problems(api, database or get_database_settings())
    if problems:
        raise ConfigurationError("Unsafe production configuration: " + "; ".join(problems))

    gemini = gemini or get_gemini_settings()
    key = gemini.gemini_api_key.get_secret_value().strip() if gemini.gemini_api_key else ""
    if not (key and gemini.gemini_model and gemini.gemini_embedding_model):
        # Not fatal: records, tickets and approvals work, and chat hands cases to a person.
        logger.warning("Gemini is not configured: chat will only escalate and uploads will fail")
