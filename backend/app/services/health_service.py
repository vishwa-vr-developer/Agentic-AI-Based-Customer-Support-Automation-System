"""Readiness checks. Results are single words: no versions, addresses or driver errors.

The AI service is only checked for configuration (no network call), and does not make
the API unready: record endpoints work without it.
"""

from __future__ import annotations

import logging
from functools import lru_cache

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.gemini_config import get_gemini_settings
from app.database.config import PROJECT_ROOT
from app.database.connection import check_database_health, get_engine, safe_error

logger = logging.getLogger(__name__)


@lru_cache
def _schema_head() -> str:
    config = Config()
    config.set_main_option("script_location", str(PROJECT_ROOT / "backend" / "alembic"))
    return ScriptDirectory.from_config(config).get_current_head()


def _ai_configured() -> bool:
    settings = get_gemini_settings()
    key = settings.gemini_api_key.get_secret_value().strip() if settings.gemini_api_key else ""
    return bool(key and settings.gemini_model and settings.gemini_embedding_model)


def check_readiness(engine: Engine | None = None) -> tuple[bool, dict[str, str]]:
    checks = {"database": "failed", "vector_store": "failed", "schema": "failed"}
    try:
        engine = engine or get_engine()
        health = check_database_health(engine)
        if health.connected:
            checks["database"] = "ok"
            checks["vector_store"] = "ok" if health.healthy else "failed"
            with engine.connect() as connection:
                current = connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
            checks["schema"] = "ok" if current == _schema_head() else "outdated"
    except SQLAlchemyError as exc:
        logger.warning("Readiness check failed: %s", safe_error(exc))
    except Exception as exc:  # e.g. DATABASE_URL missing
        logger.warning("Readiness check failed: %s", type(exc).__name__)
    ready = all(value == "ok" for value in checks.values())
    checks["ai_service"] = "configured" if _ai_configured() else "not_configured"
    return ready, checks
