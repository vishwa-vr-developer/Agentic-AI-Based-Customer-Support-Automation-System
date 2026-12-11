"""Persistent LangGraph checkpoints in PostgreSQL (``langgraph-checkpoint-postgres``).

The checkpoint tables are created in their own schema (default ``langgraph``) inside the
application database. SQLAlchemy models and Alembic only look at ``public``, so neither
side can disturb the other.

The synchronous saver is used on purpose: psycopg's async mode does not work with the
default Windows event loop. Async callers run the graph in a worker thread.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg import sql
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout
from sqlalchemy.engine import make_url

from app.core.exceptions import CheckpointError
from app.database.config import resolve_database_url
from app.database.connection import mask_url, safe_error
from app.workflows.configuration import WorkflowSettings, get_workflow_settings

logger = logging.getLogger(__name__)


def to_conninfo(sqlalchemy_url: str) -> str:
    """``postgresql+psycopg://...`` -> the plain libpq URL psycopg expects."""
    return make_url(sqlalchemy_url).set(drivername="postgresql").render_as_string(hide_password=False)


@dataclass
class PostgresCheckpointer:
    saver: PostgresSaver
    pool: ConnectionPool

    def close(self) -> None:
        self.pool.close()


def open_postgres_checkpointer(
    database_url: str | None = None, settings: WorkflowSettings | None = None
) -> PostgresCheckpointer:
    """Create the schema and tables if needed and return a pooled saver.

    ``database_url`` defaults to ``DATABASE_URL``. Safe to call repeatedly.

    Raises:
        CheckpointError: the database is unreachable or setup failed. There is no
            fallback to in-memory storage.
    """
    settings = settings or get_workflow_settings()
    url = database_url or resolve_database_url()
    conninfo = to_conninfo(url)
    schema = settings.checkpoint_schema
    pool: ConnectionPool | None = None
    try:
        with psycopg.connect(conninfo, autocommit=True, connect_timeout=10) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(schema)))
        pool = ConnectionPool(
            conninfo,
            min_size=1,
            max_size=settings.checkpoint_pool_size,
            timeout=15,
            check=ConnectionPool.check_connection,
            kwargs={
                "autocommit": True,
                "row_factory": dict_row,
                "prepare_threshold": 0,
                "options": f"-c search_path={schema}",
            },
            open=False,
        )
        pool.open(wait=True, timeout=15)
        saver = PostgresSaver(pool)
        saver.setup()
    except (psycopg.Error, PoolTimeout) as exc:
        if pool is not None:
            pool.close()
        logger.error("Checkpointer setup failed for %s: %s", mask_url(url), safe_error(exc))
        raise CheckpointError("Could not initialise workflow state storage") from exc
    logger.info("PostgreSQL checkpointer ready (%s, schema=%s)", mask_url(url), schema)
    return PostgresCheckpointer(saver=saver, pool=pool)
