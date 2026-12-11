"""What happens when a dependency fails: safe answer, nothing half-done, state kept."""

from __future__ import annotations

import logging

import pytest
from sqlalchemy.orm import sessionmaker

from app.database.connection import create_db_engine
from app.models import AgentExecutionLog, AuditLog, EscalationRequest, Message, Refund, SupportTicket
from app.repositories import audit_repository
from app.tools.toolkit import SupportTools
from tests.fixtures import ai_fakes
from tests.fixtures.business_fakes import rules

OUTAGE = ai_fakes.api_error(503)


def test_a_gemini_outage_hands_the_case_to_a_person_with_bounded_retries(api) -> None:
    api.brain.classification = api.brain.sentiment = api.brain.summary = api.brain.reply = OUTAGE
    response = api.chat("Where is my order?")
    body = response.json()

    assert response.status_code == 200 and body["status"] == "escalated"
    assert body["ticket_number"] and "503" not in body["message"]
    # One call with its retries (1 + GEMINI_MAX_RETRIES), not one such series per agent.
    assert api.brain.kinds() == ["classification"] * 4
    assert len(api.shop.query(SupportTicket)) == 1
    assert [m.message_content for m in api.shop.query(Message)][0] == "Where is my order?"


def test_an_unusable_classification_does_not_disable_the_other_model_calls(api) -> None:
    api.brain.classification = {"intent": "NOT_AN_INTENT"}
    api.chat("Where is my order?")
    assert "sentiment" in api.brain.kinds() and "summary" in api.brain.kinds()


def test_a_rate_limited_reply_is_reported_as_a_safe_failure(api) -> None:
    api.expect("GENERAL_QUERY")
    api.brain.reply = ai_fakes.api_error(429, "RESOURCE_EXHAUSTED")
    document = b"Lamps carry a twelve month warranty."
    api.post("/knowledge-base/documents", api.admin, files={"file": ("w.txt", document, "text/plain")},
             data={"visibility": "PUBLIC"})
    body = api.chat("What warranty do lamps carry?").json()
    assert body["status"] == "failed" and "429" not in body["message"]
    assert "RESOURCE" not in body["message"]


def test_an_embedding_outage_does_not_stop_the_conversation(api, monkeypatch) -> None:
    api.expect("GENERAL_QUERY")
    retriever = api.container.agents.deps.retriever
    monkeypatch.setattr(retriever.retriever.embeddings.service, "generate_embedding",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("embedding down")))
    response = api.chat("What is your return policy?")
    assert response.status_code == 200 and response.json()["status"] == "escalated"
    assert "embedding down" not in response.text


def test_a_failing_agent_step_is_contained(api, monkeypatch) -> None:
    order = api.shop.order()
    api.expect("ORDER_TRACKING", order_number=order.order_number)
    monkeypatch.setattr(api.container.agents.deps.tools.orders, "get_order",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("secret internal detail")))
    response = api.chat(f"Where is {order.order_number}?")
    assert response.status_code == 200 and "secret internal detail" not in response.text
    assert any(log.execution_status == "FAILED" for log in api.shop.query(AgentExecutionLog))


def test_a_failure_inside_a_refund_transaction_leaves_no_partial_record(shop, monkeypatch) -> None:
    order = shop.order()

    def fail(*args, **kwargs):
        raise RuntimeError("audit store unavailable")

    monkeypatch.setattr(audit_repository, "record", fail)
    result = shop.tools.refunds.request_refund(shop.me, order.order_number, idempotency_key="tx-1")
    assert not result.ok
    assert not shop.query(Refund) and not shop.query(EscalationRequest) and not shop.query(SupportTicket)

    monkeypatch.undo()
    assert shop.tools.refunds.request_refund(shop.me, order.order_number, idempotency_key="tx-1").ok
    assert len(shop.query(Refund)) == 1 and shop.query(AuditLog)


def test_retrying_the_same_refund_request_creates_it_once(api) -> None:
    order = api.shop.order()
    first = api.data(api.refund(order.order_number, key="retry-key-0001"), 201)
    again = api.refund(order.order_number, key="retry-key-0001")
    assert again.status_code in (200, 201)
    assert again.json()["data"]["refund"]["refund_number"] == first["refund"]["refund_number"]
    assert len(api.shop.query(Refund)) == 1


@pytest.fixture
def unreachable_database():
    engine = create_db_engine("postgresql+psycopg://nobody:unused-password@127.0.0.1:1/none",
                              connect_args={"connect_timeout": 2})
    yield sessionmaker(engine, expire_on_commit=False)
    engine.dispose()


def test_an_unreachable_database_gives_a_safe_503(api, unreachable_database, caplog) -> None:
    headers = api.me
    api.container.session_factory = unreachable_database
    api.container.tools = SupportTools.create(unreachable_database, rules())
    with caplog.at_level(logging.WARNING):
        for method, path, extra in (("get", "/customers/me/orders", {"headers": headers}),
                                    ("post", "/auth/login", {"data": {"username": "a@b.test",
                                                                      "password": "p" * 12}})):
            response = api.client.request(method.upper(), f"/api/v1{path}", **extra)
            assert response.status_code == 503, response.text
            assert response.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
            for leak in ("127.0.0.1", "nobody", "unused-password", "psycopg"):
                assert leak not in response.text
    assert "unused-password" not in caplog.text


# ---------------------------------------------------------------- traceability
def test_one_request_id_links_the_log_the_agent_trace_and_the_audit_trail(api, caplog) -> None:
    order = api.shop.order()
    api.expect("REFUND_REQUEST", order_number=order.order_number)
    request_id = "trace-me-0123456789"
    with caplog.at_level(logging.INFO, logger="app"):
        response = api.post("/chat", headers={"X-Request-ID": request_id},
                            json={"message": f"I want a refund for {order.order_number}, it is broken"})
    assert response.headers["X-Request-ID"] == request_id
    assert {log.meta["request_id"] for log in api.shop.query(AgentExecutionLog)} == {request_id}
    assert {row.details.get("request_id") for row in api.shop.query(AuditLog)} == {request_id}
    assert any(record.getMessage().startswith("retrieval:") for record in caplog.records)
