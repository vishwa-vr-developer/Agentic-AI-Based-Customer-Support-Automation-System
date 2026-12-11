"""Connectivity, session management, transactions and health check."""

from __future__ import annotations

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.exceptions import DatabaseConnectionError
from app.database.connection import (
    check_database_health,
    create_db_engine,
    require_connection,
)
from app.database.session import create_session_factory, session_scope
from app.models import User, UserRole


def test_postgresql_connectivity(test_engine: Engine) -> None:
    with test_engine.connect() as conn:
        assert conn.execute(text("SELECT 1")).scalar() == 1
        assert int(str(conn.execute(text("SHOW server_version_num")).scalar())) >= 140000


def test_session_creation(test_engine: Engine) -> None:
    factory = create_session_factory(test_engine)
    with factory() as session:
        assert isinstance(session, Session)
        assert session.execute(text("SELECT 2")).scalar() == 2


def test_connection_pool_is_configured(test_engine: Engine) -> None:
    pool = test_engine.pool
    assert pool.size() == 2  # from the conftest override
    assert test_engine.pool._pre_ping is True  # noqa: SLF001


def test_require_connection_hides_details_on_failure() -> None:
    bad = create_db_engine(
        "postgresql+psycopg://nobody:hunter2@127.0.0.1:1/none", pool_size=1, max_overflow=0
    )
    with pytest.raises(DatabaseConnectionError) as info:
        require_connection(bad)
    assert "hunter2" not in str(info.value)
    assert isinstance(info.value.__cause__, OperationalError)  # raw error is chained, not shown
    bad.dispose()


def test_health_check_reports_unreachable_database_without_raising() -> None:
    bad = create_db_engine(
        "postgresql+psycopg://nobody:hunter2@127.0.0.1:1/none", pool_size=1, max_overflow=0
    )
    health = check_database_health(bad)
    assert health.connected is False and health.healthy is False
    assert health.errors and all("hunter2" not in e for e in health.errors)
    bad.dispose()


def test_health_check_on_real_database(migrated_engine: Engine) -> None:
    health = check_database_health(migrated_engine)
    assert health.connected
    assert health.latency_ms is not None
    assert health.pgvector_installed and health.vector_operations_ok
    assert health.embedding_dimension == health.expected_embedding_dimension == 768
    assert health.healthy, health.errors


def test_session_scope_rolls_back_on_error(migrated_engine: Engine) -> None:
    factory = create_session_factory(migrated_engine)
    email = "rollback-check@example.com"
    with pytest.raises(RuntimeError):
        with session_scope(factory) as session:
            session.add(User(email=email, hashed_password="!x", full_name="Rollback", role=UserRole.CUSTOMER))
            session.flush()
            raise RuntimeError("boom")
    with factory() as check:
        assert check.scalar(select(User).where(User.email == email)) is None
