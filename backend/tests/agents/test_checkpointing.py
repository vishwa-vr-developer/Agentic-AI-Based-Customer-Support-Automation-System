"""Persistent checkpoints and trace logging against the real PostgreSQL TEST database.

Each test works in its own throwaway schema, which is dropped afterwards. pgvector is
not required. The development database is never touched.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, create_engine, select, text
from sqlalchemy.orm import sessionmaker

from app.core.exceptions import CheckpointError, HumanReviewError
from app.database.base import Base
from app.models import AgentExecutionLog, Conversation, Customer, User, UserRole
from app.schemas.agents import ResponseStatus
from app.services.agent_service import AgentService
from app.workflows.checkpointing import open_postgres_checkpointer
from app.workflows.configuration import WorkflowSettings
from app.workflows.tracing import SqlTraceRecorder
from tests.fixtures.agent_fakes import CUSTOMER, FakeBrain, classification, decision, make_deps


def drop_schema(engine: Engine, schema: str) -> None:
    assert schema.startswith("t_"), "only throwaway schemas may be dropped"
    with engine.begin() as conn:
        conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))


@pytest.fixture
def settings(test_engine: Engine) -> Iterator[WorkflowSettings]:
    schema = f"t_lg_{uuid.uuid4().hex[:12]}"
    yield WorkflowSettings(_env_file=None, checkpoint_schema=schema)
    drop_schema(test_engine, schema)


@pytest.fixture
def new_service(test_database_url: str, settings: WorkflowSettings) -> Iterator:
    """Factory: every call is a fresh service with its own connections (like a restart)."""
    opened = []

    def factory(brain: FakeBrain | None = None, recorder: SqlTraceRecorder | None = None) -> AgentService:
        checkpointer = open_postgres_checkpointer(test_database_url, settings)
        opened.append(checkpointer)
        return AgentService(make_deps(brain or FakeBrain()), checkpointer.saver, recorder)

    yield factory
    for checkpointer in opened:
        checkpointer.close()


def send(service: AgentService, conversation: uuid.UUID, message: str, customer: uuid.UUID = CUSTOMER):
    return service.process_customer_message(
        conversation_id=conversation, customer_id=customer, message=message
    )


def state_of(service: AgentService, conversation: uuid.UUID):
    return service.get_conversation_state(conversation, requester_role=UserRole.ADMIN)


def refund_brain() -> FakeBrain:
    return FakeBrain(classification=classification("REFUND_REQUEST", order_number="ORD-1001"))


def test_checkpoint_tables_are_created_in_their_own_schema(new_service, settings, test_engine):
    new_service().initialize_agent_graph()
    with test_engine.connect() as conn:
        tables = set(conn.scalars(
            text("SELECT table_name FROM information_schema.tables WHERE table_schema = :s"),
            {"s": settings.checkpoint_schema},
        ))
    assert {"checkpoints", "checkpoint_writes", "checkpoint_blobs"} <= tables


def test_state_survives_a_restart(new_service):
    conversation = uuid.uuid4()
    send(new_service(), conversation, "First message")

    second = new_service()
    assert state_of(second, conversation)["conversation_history"][0]["content"] == "First message"
    send(second, conversation, "Second message")
    history = state_of(new_service(), conversation)["conversation_history"]
    assert [m["content"] for m in history if m["role"] == "customer"] == ["First message", "Second message"]


def test_threads_are_isolated(new_service):
    service = new_service()
    first, second = uuid.uuid4(), uuid.uuid4()
    send(service, first, "one")
    send(service, second, "two")
    assert len(state_of(service, first)["conversation_history"]) == 2
    assert state_of(service, uuid.uuid4()) is None


@pytest.mark.parametrize(("approved", "status"), [(True, "APPROVED"), (False, "REJECTED")])
def test_interrupt_is_resumed_after_a_restart(new_service, approved, status):
    conversation = uuid.uuid4()
    paused = send(new_service(refund_brain()), conversation, "Please refund ORD-1001")
    assert paused.status is ResponseStatus.AWAITING_HUMAN_REVIEW

    restarted = new_service(refund_brain())
    assert state_of(restarted, conversation)["human_review_status"] == "PENDING"
    response = restarted.resume_human_review(conversation, decision(approved))
    assert response.status is ResponseStatus.REVIEW_COMPLETED
    assert state_of(new_service(), conversation)["human_review_status"] == status
    with pytest.raises(HumanReviewError):
        new_service().resume_human_review(conversation, decision(True))


def test_unreachable_database_raises_instead_of_falling_back():
    with pytest.raises(CheckpointError) as caught:
        open_postgres_checkpointer(
            "postgresql+psycopg://nobody:not-a-password@127.0.0.1:1/none_test",
            WorkflowSettings(_env_file=None),
        )
    assert "not-a-password" not in str(caught.value)


# ------------------------------------------------------- agent_execution_logs
@pytest.fixture
def log_db(test_engine: Engine, test_database_url: str) -> Iterator[sessionmaker]:
    """Only the four tables the trace log needs, in a throwaway schema."""
    schema = f"t_log_{uuid.uuid4().hex[:12]}"
    with test_engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(test_database_url, connect_args={"options": f"-c search_path={schema}"})
    tables = [m.__table__ for m in (User, Customer, Conversation, AgentExecutionLog)]
    Base.metadata.create_all(engine, tables=tables)
    yield sessionmaker(bind=engine, expire_on_commit=False)
    engine.dispose()
    drop_schema(test_engine, schema)


def create_conversation(factory: sessionmaker) -> tuple[uuid.UUID, uuid.UUID]:
    with factory() as session, session.begin():
        user = User(email="trace@test.invalid", hashed_password="!unusable", full_name="Test Fixture")
        customer = Customer(user=user)
        conversation = Conversation(customer=customer)
        session.add(conversation)
    return conversation.id, customer.id


def test_execution_trace_is_logged_once_per_agent_step(new_service, log_db):
    conversation, customer = create_conversation(log_db)
    service = new_service(refund_brain(), SqlTraceRecorder(log_db))
    send(service, conversation, "Please refund ORD-1001", customer)
    service.resume_human_review(conversation, decision(True))

    with log_db() as session:
        rows = session.scalars(select(AgentExecutionLog)).all()
    trace = service.get_execution_trace(conversation, requester_role=UserRole.ADMIN)
    assert sorted(r.agent_name for r in rows) == sorted(e["agent"] for e in trace)
    assert all(r.execution_time_ms >= 0 and r.input_summary is None for r in rows)


def test_trace_logging_skips_unknown_conversations(log_db):
    event = {"agent": "supervisor", "status": "SUCCESS"}
    assert SqlTraceRecorder(log_db).record_turn(uuid.uuid4(), [event]) == 0


def test_trace_logging_disables_itself_without_tables(test_engine):
    recorder = SqlTraceRecorder(sessionmaker(bind=test_engine.execution_options(
        schema_translate_map={None: "t_does_not_exist"}
    )))
    event = {"agent": "supervisor", "status": "SUCCESS"}
    assert recorder.record_turn(uuid.uuid4(), [event]) == 0
    assert recorder._disabled is True
