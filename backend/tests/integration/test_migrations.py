"""Alembic migration execution against the isolated test database."""

from __future__ import annotations

import uuid

from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, inspect, text

from app.database.base import Base
import app.models  # noqa: F401

from tests.conftest import alembic_config

EXPECTED_TABLES = {
    "users", "customers", "products", "orders", "payments", "support_tickets",
    "conversations", "messages", "knowledge_documents", "document_chunks",
    "escalation_requests", "agent_execution_logs",
    "order_items", "refunds", "ticket_events", "audit_logs",  # Phase 6
}


def test_single_head_revision(test_database_url: str) -> None:
    script = ScriptDirectory.from_config(alembic_config(test_database_url))
    assert len(script.get_heads()) == 1


def test_upgrade_creates_all_tables_and_extension(migrated_engine: Engine) -> None:
    inspector = inspect(migrated_engine)
    assert EXPECTED_TABLES <= set(inspector.get_table_names())
    assert set(Base.metadata.tables) == EXPECTED_TABLES
    with migrated_engine.connect() as conn:
        assert conn.execute(text("SELECT 1 FROM pg_extension WHERE extname='vector'")).scalar() == 1
        version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
    assert version == ScriptDirectory.from_config(
        alembic_config("postgresql+psycopg://x:x@localhost/x_test")
    ).get_current_head()


def test_hnsw_cosine_index_exists(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as conn:
        definition = conn.execute(
            text("SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_document_chunks_embedding_hnsw'")
        ).scalar()
    assert definition is not None
    assert "hnsw" in definition and "vector_cosine_ops" in definition


def test_models_and_migration_have_no_drift(migrated_engine: Engine, test_database_url: str) -> None:
    """Autogenerate against a migrated database must find nothing left to add."""
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    with migrated_engine.connect() as conn:
        context = MigrationContext.configure(conn, opts={"compare_type": True})
        diff = compare_metadata(context, Base.metadata)
    assert diff == [], diff


def test_downgrade_then_upgrade_round_trip(migrated_engine: Engine, test_database_url: str) -> None:
    cfg = alembic_config(test_database_url)
    try:
        command.downgrade(cfg, "base")
        remaining = set(inspect(migrated_engine).get_table_names()) & EXPECTED_TABLES
        assert remaining == set()
    finally:
        command.upgrade(cfg, "head")  # always restore the schema for the other tests
    assert EXPECTED_TABLES <= set(inspect(migrated_engine).get_table_names())


def test_phase7_upgrade_keeps_conversations(migrated_engine: Engine, test_database_url: str) -> None:
    cfg = alembic_config(test_database_url)
    user, customer, conversation = (uuid.uuid4() for _ in range(3))
    ids = {"u": user, "c": customer, "v": conversation, "tag": conversation.hex[:10]}

    def run(sql: str):
        with migrated_engine.begin() as conn:
            result = conn.execute(text(sql), ids)
            return result.fetchall() if result.returns_rows else None

    try:
        command.downgrade(cfg, "c7d2e4f6a1b9")
        run("INSERT INTO users (id, email, hashed_password, full_name) "
            "VALUES (:u, :tag || '@example.com', '!', 'Before Phase Seven')")
        run("INSERT INTO customers (id, user_id) VALUES (:c, :u)")
        run("INSERT INTO conversations (id, customer_id) VALUES (:v, :c)")
        command.upgrade(cfg, "head")
        assert run("SELECT archived_at FROM conversations WHERE id = :v")[0][0] is None
    finally:
        command.upgrade(cfg, "head")
        run("DELETE FROM conversations WHERE id = :v")
        run("DELETE FROM customers WHERE id = :c")
        run("DELETE FROM users WHERE id = :u")


def test_phase6_upgrade_preserves_existing_rows(migrated_engine: Engine, test_database_url: str) -> None:
    """Rows written under the Phase 5 schema survive the upgrade; downgrade stays valid."""
    cfg = alembic_config(test_database_url)
    user, customer, ticket, escalation = (uuid.uuid4() for _ in range(4))
    ids = {"u": user, "c": customer, "t": ticket, "e": escalation, "tag": ticket.hex[:10]}

    def run(sql: str):
        with migrated_engine.begin() as conn:
            result = conn.execute(text(sql), ids)
            return result.fetchall() if result.returns_rows else None

    try:
        command.downgrade(cfg, "b5a1c9d2e7f3")
        run("INSERT INTO users (id, email, hashed_password, full_name) "
            "VALUES (:u, :tag || '@example.com', '!', 'Before Phase Six')")
        run("INSERT INTO customers (id, user_id) VALUES (:c, :u)")
        run("INSERT INTO support_tickets (id, customer_id, ticket_number, subject, description, category) "
            "VALUES (:t, :c, :tag, 's', 'd', 'OTHER')")
        run("INSERT INTO escalation_requests (id, customer_id, ticket_id, reason) VALUES (:e, :c, :t, 'old')")

        command.upgrade(cfg, "head")
        row = run("SELECT reason, requires_approval, context::text, conversation_id "
                  "FROM escalation_requests WHERE id = :e")[0]
        assert tuple(row) == ("old", False, "{}", None)
        run("UPDATE support_tickets SET status = 'ESCALATED' WHERE id = :t")

        command.downgrade(cfg, "b5a1c9d2e7f3")
        assert run("SELECT status FROM support_tickets WHERE id = :t")[0][0] == "IN_PROGRESS"
    finally:
        command.upgrade(cfg, "head")
        run("DELETE FROM escalation_requests WHERE id = :e")
        run("DELETE FROM support_tickets WHERE id = :t")
        run("DELETE FROM customers WHERE id = :c")
        run("DELETE FROM users WHERE id = :u")
