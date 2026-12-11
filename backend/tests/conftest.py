"""Shared fixtures for database tests.

Safety rules enforced here:
  * tests only ever use TEST_DATABASE_URL, whose database name MUST end in ``_test``;
  * every test runs inside a transaction that is rolled back afterwards;
  * if PostgreSQL or pgvector is unavailable the dependent tests are SKIPPED with the
    real reason (visible with ``-rs``), never silently passed;
  * with REQUIRE_TEST_DATABASE=1 (used by CI) they FAIL instead of skipping.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.exceptions import ConfigurationError
from app.database.config import get_database_settings, resolve_database_url
from app.database.connection import create_db_engine, safe_error

BACKEND_DIR = Path(__file__).resolve().parents[1]
TESTS_DIR = BACKEND_DIR / "tests"
CATEGORIES = ("unit", "integration", "api", "agents", "rag", "security", "performance", "frontend", "evaluation")


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--live", action="store_true", help="also run tests that call the real Gemini API")


def pytest_configure(config: pytest.Config) -> None:
    """Without --live no test can reach Gemini, whatever key is in the developer's .env."""
    if not config.getoption("--live"):
        os.environ["GEMINI_API_KEY"] = ""  # environment variables win over .env


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Mark every test with its folder, and never call the real API unless asked to."""
    kept, live = [], []
    for item in items:
        folder = Path(item.fspath).relative_to(TESTS_DIR).parts[0]
        if folder in CATEGORIES:
            item.add_marker(getattr(pytest.mark, folder))
        (live if item.get_closest_marker("live") else kept).append(item)
    if live and not config.getoption("--live"):
        config.hook.pytest_deselected(items=live)
        items[:] = kept


def database_unavailable(reason: str) -> None:
    if os.environ.get("REQUIRE_TEST_DATABASE") == "1":
        pytest.fail(reason, pytrace=False)
    pytest.skip(reason)


def alembic_config(url: str) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.attributes["database_url"] = url
    return cfg


@pytest.fixture(scope="session")
def test_database_url() -> str:
    try:
        url = resolve_database_url(get_database_settings(), testing=True)
    except ConfigurationError as exc:
        database_unavailable(f"test database not configured: {exc}")
    name = make_url(url).database or ""
    if not name.endswith("_test"):
        pytest.exit(
            f"Refusing to run: TEST_DATABASE_URL database '{name}' must end with '_test'",
            returncode=3,
        )
    return url


@pytest.fixture(scope="session")
def test_engine(test_database_url: str) -> Iterator[Engine]:
    engine = create_db_engine(test_database_url, pool_size=2, max_overflow=2)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        engine.dispose()
        database_unavailable(f"PostgreSQL test database unreachable: {safe_error(exc)}")
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def pgvector_available(test_engine: Engine) -> bool:
    with test_engine.connect() as conn:
        found = conn.execute(
            text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")
        ).scalar()
    if not found:
        database_unavailable(
            "pgvector is not installed on this PostgreSQL server "
            "(see docs/DATABASE_ARCHITECTURE.md, 'pgvector setup')"
        )
    return True


@pytest.fixture(scope="session")
def migrated_engine(test_engine: Engine, pgvector_available: bool, test_database_url: str) -> Engine:
    """Test database brought to the Alembic head revision (this exercises the migration)."""
    command.upgrade(alembic_config(test_database_url), "head")
    return test_engine


@pytest.fixture
def db_session(migrated_engine: Engine) -> Iterator[Session]:
    """A session whose work is rolled back at the end of the test.

    The session joins an outer transaction through a SAVEPOINT, so tests may call
    ``commit()``/``rollback()`` and trigger constraint errors without leaking data.
    """
    connection = migrated_engine.connect()
    outer = connection.begin()
    session = Session(
        bind=connection,
        join_transaction_mode="create_savepoint",
        autoflush=False,
        expire_on_commit=False,
    )
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        connection.close()


@pytest.fixture
def knowledge_base(migrated_engine: Engine, tmp_path: Path) -> Iterator:
    """Ingestion/retrieval services whose database work is rolled back after the test."""
    from tests.fixtures.helpers import make_user
    from tests.fixtures.rag_fakes import KnowledgeBase, lexical_embeddings, rag_settings
    from app.models import UserRole
    from app.rag.ingestion_service import IngestionService

    connection = migrated_engine.connect()
    outer = connection.begin()

    def factory() -> Session:
        return Session(
            bind=connection, join_transaction_mode="create_savepoint",
            autoflush=False, expire_on_commit=False,
        )

    with factory() as session:
        admin_id = make_user(session, UserRole.ADMIN).id
        session.commit()
    settings = rag_settings(tmp_path / "store")
    embeddings, client = lexical_embeddings()
    yield KnowledgeBase(
        factory, admin_id, settings, embeddings, client,
        IngestionService(factory, embeddings, settings),
    )
    outer.rollback()
    connection.close()


@pytest.fixture
def shop(migrated_engine: Engine) -> Iterator:
    """Business tools over fictional records; everything is rolled back after the test."""
    from tests.fixtures.business_fakes import build_shop

    connection = migrated_engine.connect()
    outer = connection.begin()

    def factory() -> Session:
        return Session(
            bind=connection, join_transaction_mode="create_savepoint",
            autoflush=False, expire_on_commit=False,
        )

    yield build_shop(factory)
    outer.rollback()
    connection.close()


@pytest.fixture
def api_factory(shop, tmp_path: Path):
    """Build the real API over the fictional shop, with chosen API settings."""
    from tests.fixtures.api_fakes import build_api

    return lambda **settings: build_api(shop, tmp_path, **settings)


@pytest.fixture
def api(api_factory):
    return api_factory()
