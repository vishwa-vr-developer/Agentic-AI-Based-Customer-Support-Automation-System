"""Engine creation, connection health checks and pgvector verification.

Credentials are never logged: URLs are always rendered with the password hidden and
driver errors are reduced to their type and first line before logging.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from functools import lru_cache

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

from app.core.exceptions import (
    DatabaseConnectionError,
    DatabaseError,
    PgVectorUnavailableError,
)
from app.database.config import DatabaseSettings, get_database_settings, resolve_database_url

logger = logging.getLogger(__name__)


def mask_url(url: str) -> str:
    """Render a database URL with the password replaced by ``***``."""
    return make_url(url).render_as_string(hide_password=True)


def safe_error(exc: BaseException) -> str:
    """Short, credential-free description of an exception for logs and health output."""
    original = getattr(exc, "orig", None) or exc
    first_line = (str(original).strip().splitlines() or [""])[0]
    return f"{type(original).__name__}: {first_line}"[:300]


def create_db_engine(
    url: str,
    settings: DatabaseSettings | None = None,
    **overrides: object,
) -> Engine:
    """Create an engine with connection pooling, pre-ping and a connect timeout."""
    cfg = settings or get_database_settings()
    options: dict[str, object] = {
        "pool_size": cfg.db_pool_size,
        "max_overflow": cfg.db_max_overflow,
        "pool_timeout": cfg.db_pool_timeout,
        "pool_recycle": cfg.db_pool_recycle,
        "pool_pre_ping": True,  # transparently replace connections dropped by the server
        "echo": cfg.db_echo,
        "connect_args": {"connect_timeout": cfg.db_connect_timeout},
    }
    options.update(overrides)
    engine = create_engine(url, **options)
    logger.info(
        "Database engine created for %s (pool_size=%s, max_overflow=%s)",
        mask_url(url),
        options.get("pool_size"),
        options.get("max_overflow"),
    )
    return engine


@lru_cache
def get_engine() -> Engine:
    """Process-wide engine for the development/production database."""
    return create_db_engine(resolve_database_url())


@lru_cache
def get_test_engine() -> Engine:
    """Process-wide engine for the isolated test database."""
    return create_db_engine(resolve_database_url(testing=True))


def dispose_engines() -> None:
    """Close all pooled connections (used at shutdown and in tests)."""
    for factory in (get_engine, get_test_engine):
        if factory.cache_info().currsize:
            factory().dispose()
            factory.cache_clear()


# --------------------------------------------------------------------------- #
# pgvector helpers
# --------------------------------------------------------------------------- #
def ensure_pgvector_extension(engine: Engine) -> str:
    """Run ``CREATE EXTENSION IF NOT EXISTS vector`` and return the extension version.

    Raises:
        PgVectorUnavailableError: if the extension files are not installed on the server
            or the connected role lacks the privilege to create it.
        DatabaseConnectionError: if the server cannot be reached.
    """
    try:
        with engine.connect() as conn:
            available = conn.execute(
                text("SELECT default_version FROM pg_available_extensions WHERE name = 'vector'")
            ).scalar()
            if available is None:
                raise PgVectorUnavailableError(
                    "The pgvector extension is not installed on this PostgreSQL server. "
                    "See docs/DATABASE_ARCHITECTURE.md (pgvector setup)."
                )
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            conn.commit()
            version = conn.execute(
                text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            ).scalar_one()
            return str(version)
    except PgVectorUnavailableError:
        raise
    except SQLAlchemyError as exc:
        logger.error("Could not enable pgvector: %s", safe_error(exc))
        raise PgVectorUnavailableError(
            "Could not enable the pgvector extension (missing privilege or connection problem). "
            "A superuser must run: CREATE EXTENSION IF NOT EXISTS vector;"
        ) from exc


def get_embedding_column_dimension(engine: Engine) -> int | None:
    """Dimension of ``document_chunks.embedding`` as stored in PostgreSQL (None if absent)."""
    query = text(
        "SELECT a.atttypmod FROM pg_attribute a "
        "WHERE a.attrelid = to_regclass('public.document_chunks') "
        "AND a.attname = 'embedding' AND NOT a.attisdropped"
    )
    with engine.connect() as conn:
        value = conn.execute(query).scalar()
    return int(value) if value is not None and int(value) > 0 else None


# --------------------------------------------------------------------------- #
# Health check
# --------------------------------------------------------------------------- #
@dataclass
class DatabaseHealth:
    """Result of :func:`check_database_health`. Contains no credentials."""

    connected: bool = False
    latency_ms: float | None = None
    server_version: str | None = None
    pgvector_installed: bool = False
    pgvector_version: str | None = None
    vector_operations_ok: bool = False
    embedding_dimension: int | None = None
    expected_embedding_dimension: int | None = None
    errors: list[str] = field(default_factory=list)

    @property
    def dimension_matches(self) -> bool | None:
        """None when the table does not exist yet (before the first migration)."""
        if self.embedding_dimension is None:
            return None
        return self.embedding_dimension == self.expected_embedding_dimension

    @property
    def healthy(self) -> bool:
        return (
            self.connected
            and self.pgvector_installed
            and self.vector_operations_ok
            and self.dimension_matches is not False
        )


def check_database_health(engine: Engine | None = None) -> DatabaseHealth:
    """Probe connectivity, pgvector availability, vector operators and dimension.

    Never raises: problems are reported in :attr:`DatabaseHealth.errors` so callers
    (and a future ``/health`` endpoint) can expose a safe summary.
    """
    health = DatabaseHealth(
        expected_embedding_dimension=get_database_settings().embedding_dimension
    )
    try:
        engine = engine or get_engine()
        started = time.perf_counter()
        # AUTOCOMMIT so one failing probe does not abort the others.
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.execute(text("SELECT 1"))
            health.latency_ms = round((time.perf_counter() - started) * 1000, 2)
            health.connected = True
            health.server_version = str(conn.execute(text("SHOW server_version")).scalar())

            try:
                version = conn.execute(
                    text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
                ).scalar()
                if version is None:
                    health.errors.append("pgvector extension is not enabled in this database")
                else:
                    health.pgvector_installed = True
                    health.pgvector_version = str(version)
                    distance = conn.execute(
                        text("SELECT '[1,0,0]'::vector <=> '[0,1,0]'::vector")
                    ).scalar()
                    health.vector_operations_ok = distance is not None and abs(distance - 1.0) < 1e-9
                    if not health.vector_operations_ok:
                        health.errors.append("pgvector cosine operator returned an unexpected value")
            except SQLAlchemyError as exc:
                health.errors.append(f"pgvector check failed: {safe_error(exc)}")
        try:
            health.embedding_dimension = get_embedding_column_dimension(engine)
        except SQLAlchemyError as exc:
            health.errors.append(f"dimension check failed: {safe_error(exc)}")
        if health.dimension_matches is False:
            health.errors.append(
                f"document_chunks.embedding is vector({health.embedding_dimension}) but "
                f"EMBEDDING_DIMENSION is {health.expected_embedding_dimension}"
            )
    except SQLAlchemyError as exc:
        health.errors.append(f"database unreachable: {safe_error(exc)}")
        logger.warning("Database health check failed: %s", safe_error(exc))
    except DatabaseError as exc:
        health.errors.append(str(exc))
    except Exception as exc:  # configuration problems, bad URL, etc.
        health.errors.append(f"database check failed: {safe_error(exc)}")
        logger.warning("Database health check error: %s", safe_error(exc))
    return health


def require_connection(engine: Engine) -> None:
    """Raise :class:`DatabaseConnectionError` unless ``SELECT 1`` succeeds."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        logger.error("Database connection failed: %s", safe_error(exc))
        raise DatabaseConnectionError("Could not connect to the database") from exc
