"""Database package: configuration, engine, sessions and declarative base.

Nothing here connects to PostgreSQL at import time.
"""

from app.database.base import Base
from app.database.config import get_database_settings
from app.database.connection import check_database_health, get_engine
from app.database.session import get_db, get_session_factory, session_scope

__all__ = [
    "Base",
    "check_database_health",
    "get_database_settings",
    "get_db",
    "get_engine",
    "get_session_factory",
    "session_scope",
]
