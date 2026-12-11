"""Session factory, FastAPI-style dependency and transaction helpers.

Transaction policy (unit of work): one session = one transaction. It is committed
when the ``with`` block / request finishes without error and rolled back otherwise.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.database.connection import get_engine, safe_error

logger = logging.getLogger(__name__)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Build a session factory bound to ``engine``.

    ``autoflush=False`` makes flushes explicit and predictable; ``expire_on_commit=False``
    keeps returned objects usable after commit (important for API responses).
    """
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@lru_cache
def get_session_factory() -> sessionmaker[Session]:
    return create_session_factory(get_engine())


@contextmanager
def session_scope(factory: sessionmaker[Session] | None = None) -> Iterator[Session]:
    """Transactional scope: commit on success, rollback on any exception, always close."""
    session = (factory or get_session_factory())()
    try:
        yield session
        session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        logger.warning("Transaction rolled back: %s", safe_error(exc))
        raise
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()


def get_db() -> Iterator[Session]:
    """Dependency for FastAPI (``Depends(get_db)``, used from Phase 7).

    Yields a session per request; commits when the request handler succeeds and rolls
    back when it raises.
    """
    with session_scope() as session:
        yield session
