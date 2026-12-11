"""The chat endpoint drives the LangGraph workflow; approvals resume it."""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.agents.response_generation_agent import APPROVED_MESSAGE, REJECTED_MESSAGE
from app.models import (
    AgentExecutionLog,
    Conversation,
    EscalationRequest,
    EscalationStatus,
    Message,
    OrderStatus,
    Refund,
    RefundStatus,
    SenderType,
)
from app.workflows.checkpointing import open_postgres_checkpointer
from app.workflows.configuration import WorkflowSettings
from tests.fixtures.agent_fakes import FakeBrain, classification, reply
from tests.fixtures.api_fakes import Api, build_api
from tests.fixtures.business_fakes import Shop

CHAT_FIELDS = {"conversation_id", "message", "status", "requires_human_approval", "ticket_id",
               "ticket_number", "sources", "next_steps"}


def refund_chat(api: Api, order=None) -> dict:
    order = order or api.shop.order()
    api.expect("REFUND_REQUEST", order_number=order.order_number)
    response = api.chat(f"Refund {order.order_number}, it is broken")
    assert response.status_code == 200, response.text
    return response.json()


def decide(api: Api, approval_id, action: str = "approve", who=None, reason: str = "checked"):
    return api.post(f"/approvals/{approval_id}/{action}", who or api.agent, json={"reason": reason})


def pending(api: Api) -> list[dict]:
    return api.data(api.get("/approvals/pending", api.agent))["items"]


# ------------------------------------------------------------------------ chat
def test_chat_runs_the_workflow_with_database_tools(api: Api):
    order = api.shop.order(status=OrderStatus.SHIPPED, tracking_number="TRK-55")
    api.expect("ORDER_TRACKING", order_number=order.order_number)
    api.brain.reply = reply(f"{order.order_number} is on its way, tracking TRK-55.")
    response = api.chat(f"Where is {order.order_number}?")
    body = response.json()
    assert response.status_code == 200 and set(body) == CHAT_FIELDS
    assert body["status"] == "completed" and "TRK-55" in body["message"]
    assert body["requires_human_approval"] is False and body["ticket_id"] is None
    assert api.brain.kinds()[:2] == ["classification", "sentiment"]
    conversation = uuid.UUID(body["conversation_id"])
    assert api.shop.query(Conversation, id=conversation)[0].customer_id == api.shop.customer.id
    senders = [m.sender_type for m in api.shop.query(Message, conversation_id=conversation)]
    assert sorted(senders) == sorted([SenderType.CUSTOMER, SenderType.AI])
    agents = {log.agent_name for log in api.shop.query(AgentExecutionLog, conversation_id=conversation)}
    assert {"query_classification", "supervisor", "order", "response_generation"} <= agents


def test_conversation_context_is_kept_across_turns(api: Api):
    first = api.chat("Hello, my name is Sam").json()
    api.brain.calls.clear()
    second = api.chat("What did I just say?", first["conversation_id"]).json()
    assert second["conversation_id"] == first["conversation_id"]
    assert "my name is Sam" in " ".join(prompt for _, prompt in api.brain.calls)
    messages = api.data(api.get(f"/conversations/{first['conversation_id']}/messages"))
    assert messages["total"] == 4
    assert [m["sender"] for m in messages["items"]] == ["CUSTOMER", "AI", "CUSTOMER", "AI"]
    assert all("agent_name" not in m for m in messages["items"])
    newest = api.data(api.get(f"/conversations/{first['conversation_id']}/messages?order=desc&page_size=1"))
    assert newest["items"][0]["sender"] == "AI"


def test_rag_passages_reach_the_reply_through_chat(api: Api):
    policy = b"# Return policy\n\nHeadphones can be returned within fifteen days of delivery."
    api.data(api.post(
        "/knowledge-base/documents", api.admin,
        files={"file": ("returns.md", policy, "text/markdown")},
        data={"visibility": "PUBLIC", "document_name": "Return Policy"},
    ), 201)
    api.expect("GENERAL_QUERY")
    api.brain.reply = reply("Within fifteen days of delivery.", ("Return Policy - Return policy",))
    body = api.chat("Within how many days can headphones be returned?").json()
    assert body["status"] == "completed" and any("Return Policy" in s for s in body["sources"])
    assert "fifteen days" in next(prompt for kind, prompt in api.brain.calls if kind == "reply")


def test_the_caller_cannot_choose_the_customer_or_borrow_a_conversation(api: Api):
    mine = api.chat("hello").json()["conversation_id"]
    assert api.chat("show me", mine, who=api.stranger).status_code == 404
    assert api.chat("hello", str(uuid.uuid4())).status_code == 404
    forged = api.post("/chat", json={"message": "hi", "customer_id": str(api.shop.other.id)})
    assert forged.status_code == 422
    assert api.chat("   ").status_code == 422
    assert api.chat("x" * 4001).status_code == 422
    assert api.post("/chat", json={"message": "hi", "conversation_id": "abc"}).status_code == 422


def test_model_failure_gives_a_safe_reply(api: Api):
    api.brain.classification = RuntimeError("api_key=AIzaSECRET internal prompt")
    api.brain.sentiment = RuntimeError("boom")
    api.brain.summary = RuntimeError("boom")
    api.brain.reply = RuntimeError("boom")
    response = api.chat("my order is broken")
    assert response.status_code == 200
    assert "AIza" not in response.text and "boom" not in response.text and "prompt" not in response.text


def test_a_slow_turn_times_out(api_factory, monkeypatch):
    api = api_factory(chat_timeout_seconds=0.05)
    monkeypatch.setattr(api.container.agents, "process_customer_message", lambda **_: time.sleep(0.5))
    response = api.chat("hello")
    assert response.status_code == 504 and response.json()["error"]["code"] == "TIMEOUT"


# ------------------------------------------------------------------- approvals
def test_refund_through_chat_is_approved_and_resumes_the_conversation(api: Api):
    body = refund_chat(api)
    assert body["status"] == "awaiting_approval" and body["requires_human_approval"] is True
    assert body["ticket_id"] and body["ticket_number"]
    conversation = body["conversation_id"]

    waiting = api.chat("any update?", conversation).json()
    assert waiting["status"] == "awaiting_approval" and waiting["ticket_id"] == body["ticket_id"]
    assert api.client.delete(f"/api/v1/conversations/{conversation}", headers=api.me).status_code == 409

    request = pending(api)[0]
    assert request["conversation_id"] == conversation and request["expires_at"]
    detail = api.data(api.get(f"/approvals/{request['approval_id']}", api.agent))
    assert detail["refunds"][0]["status"] == "PENDING_APPROVAL" and "idempotency_key" not in detail

    result = api.data(decide(api, request["approval_id"]))
    assert result["workflow"]["resumed"] is True
    assert result["workflow"]["status"] == "review_completed"
    assert result["workflow"]["conversation_id"] == conversation
    assert result["workflow"]["customer_message"] == APPROVED_MESSAGE
    assert result["approval"]["status"] == "APPROVED"
    assert result["approval"]["decided_by_id"] == str(api.shop.agent.id)
    assert result["approval"]["decision_notes"] == "checked" and result["approval"]["decided_at"]
    assert api.shop.query(Refund)[0].status is RefundStatus.APPROVED
    messages = api.data(api.get(f"/conversations/{conversation}/messages"))["items"]
    assert messages[-1]["content"] == APPROVED_MESSAGE

    for action in ("approve", "reject"):
        again = decide(api, request["approval_id"], action)
        assert again.status_code == 409 and "already" in again.json()["message"]
    assert not pending(api)


def test_rejection_resumes_with_the_rejection_message(api: Api):
    refund_chat(api)
    result = api.data(decide(api, pending(api)[0]["approval_id"], "reject", api.admin))
    assert result["workflow"]["customer_message"] == REJECTED_MESSAGE
    assert api.shop.query(Refund)[0].status is RefundStatus.REJECTED


def test_a_decision_applies_only_to_its_own_conversation(api: Api):
    first = refund_chat(api)
    second = refund_chat(api)
    requests = {r["conversation_id"]: r["approval_id"] for r in pending(api)}
    result = api.data(decide(api, requests[second["conversation_id"]]))
    assert result["workflow"]["conversation_id"] == second["conversation_id"]
    still = api.chat("any update?", first["conversation_id"]).json()
    assert still["status"] == "awaiting_approval"
    statuses = sorted(r.status.value for r in api.shop.query(Refund))
    assert statuses == ["APPROVED", "PENDING_APPROVAL"]


def test_the_refund_endpoint_also_resumes_the_graph(api: Api):
    body = refund_chat(api)
    number = api.shop.query(Refund)[0].refund_number
    result = api.data(api.post(f"/refunds/{number}/approve", api.agent, json={"reason": "ok"}))
    assert result["refund"]["status"] == "APPROVED"
    assert result["workflow"]["resumed"] is True
    assert result["workflow"]["conversation_id"] == body["conversation_id"]


def test_expired_requests_can_only_be_rejected(api: Api):
    refund_chat(api)
    approval = uuid.UUID(pending(api)[0]["approval_id"])
    with api.shop.factory() as session:
        session.get(EscalationRequest, approval).created_at = datetime.now(UTC) - timedelta(days=8)
        session.commit()
    refused = decide(api, approval)
    assert refused.status_code == 409 and "expired" in refused.json()["message"]
    assert api.shop.query(EscalationRequest)[0].escalation_status is EscalationStatus.PENDING
    assert api.shop.query(Refund)[0].status is RefundStatus.PENDING_APPROVAL
    assert api.data(decide(api, approval, "reject"))["workflow"]["resumed"] is True


def test_unknown_and_non_approval_requests_are_refused(api: Api):
    assert decide(api, uuid.uuid4()).status_code == 404
    api.expect("GENERAL_QUERY")
    api.chat("I want to speak to a human, this is fraud and I will take legal action")
    plain = api.shop.query(EscalationRequest)[0]
    assert plain.requires_approval is False and decide(api, plain.id).status_code == 404


def test_approval_resumes_after_a_restart_with_postgres_checkpoints(
    shop: Shop, tmp_path, test_database_url: str, test_engine
):
    schema = f"t_api_{uuid.uuid4().hex[:12]}"
    settings = WorkflowSettings(_env_file=None, checkpoint_schema=schema)
    order = shop.order()
    brain = FakeBrain(classification=classification("REFUND_REQUEST", order_number=order.order_number))
    try:
        checkpointer = open_postgres_checkpointer(test_database_url, settings)
        first = build_api(shop, tmp_path, checkpointer=checkpointer.saver, brain=brain)
        body = first.chat(f"Refund {order.order_number}, it is broken").json()
        assert body["status"] == "awaiting_approval"
        checkpointer.close()

        checkpointer = open_postgres_checkpointer(test_database_url, settings)
        second = build_api(shop, tmp_path, checkpointer=checkpointer.saver, brain=brain)
        result = second.data(decide(second, pending(second)[0]["approval_id"]))
        checkpointer.close()
        assert result["workflow"]["resumed"] is True
        assert result["workflow"]["conversation_id"] == body["conversation_id"]
        assert shop.query(Refund)[0].status is RefundStatus.APPROVED
    finally:
        with test_engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))


@pytest.mark.parametrize("action", ["approve", "reject"])
def test_customers_cannot_decide_their_own_request(api: Api, action):
    refund_chat(api)
    response = decide(api, pending(api)[0]["approval_id"], action, who=api.me)
    assert response.status_code == 403
    assert api.shop.query(Refund)[0].status is RefundStatus.PENDING_APPROVAL


def test_a_decision_made_meanwhile_is_not_accepted_twice(api: Api, monkeypatch):
    refund_chat(api)
    approval = pending(api)[0]["approval_id"]

    def someone_else_first(*args, **kwargs):
        api.container.tools.approvals.decide(
            api.shop.staff, escalation_id=approval, reviewer_id=api.shop.agent.id, approved=True
        )
        return None  # the conversation is no longer waiting by the time we hold its lock

    monkeypatch.setattr(api.container.agents, "decide_approval", someone_else_first)
    response = decide(api, approval, who=api.admin)
    assert response.status_code == 409 and "already" in response.json()["message"]
    assert api.shop.query(EscalationRequest)[0].decided_by_id == api.shop.agent.id
