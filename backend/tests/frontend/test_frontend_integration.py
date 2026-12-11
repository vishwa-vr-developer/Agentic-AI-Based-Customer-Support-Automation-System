"""The Streamlit pages driven against the real API: real PostgreSQL (rolled back), real
LangGraph workflow, mocked Gemini. Pages call the application in process instead of over a
socket.
"""

from __future__ import annotations

import sys
from pathlib import Path

import httpx
import pytest

from app.models import (
    DocumentVisibility,
    EscalationStatus,
    OrderStatus,
    Refund,
    RefundStatus,
    SupportTicket,
    TicketPriority,
)
from tests.fixtures.agent_fakes import reply
from tests.fixtures.api_fakes import PASSWORD, Api

pytest.importorskip("streamlit")
sys.path.append(str(Path(__file__).resolve().parents[3] / "frontend"))

from streamlit.testing.v1 import AppTest  # noqa: E402

import config  # noqa: E402
from api import client  # noqa: E402
from auth.session import AUTH  # noqa: E402

APP_TIMEOUT = 60


class Bridge(httpx.BaseTransport):
    """Hand the frontend's requests to the in-process FastAPI application."""

    def __init__(self, api: Api) -> None:
        self.api = api

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        answer = self.api.client.request(
            request.method, request.url.raw_path.decode(), headers=dict(request.headers),
            content=request.read(),
        )
        return httpx.Response(answer.status_code, headers=dict(answer.headers), content=answer.content)


@pytest.fixture
def ui(api: Api, monkeypatch, tmp_path):
    monkeypatch.setattr(client, "transport", Bridge(api))
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / "missing.env")
    monkeypatch.setenv("BACKEND_API_URL", "http://backend.test")
    return api


def _script(module: str) -> None:
    import importlib

    importlib.import_module(f"views.{module}").render()


def _login_script() -> None:
    from auth import session
    from views import login

    if session.current() is None:
        login.render()


def sign_in(api: Api, user_id):
    """Through the login page, with a password; returns the stored session."""
    email = api.with_password(user_id)
    at = AppTest.from_function(_login_script, default_timeout=APP_TIMEOUT).run()
    at.text_input(key="login_email").input(email)
    at.text_input(key="login_password").input(PASSWORD)
    at.button[0].click().run()
    assert not at.exception, [e.message for e in at.exception]
    return at.session_state[AUTH]


def open_page(module: str, auth, **state) -> AppTest:
    at = AppTest.from_function(_script, kwargs={"module": module}, default_timeout=APP_TIMEOUT)
    at.session_state[AUTH] = auth
    for name, value in state.items():
        at.session_state[name] = value
    return check(at.run())


def check(at: AppTest) -> AppTest:
    assert not at.exception, [e.message for e in at.exception]
    return at


def click(at: AppTest, label: str) -> AppTest:
    return check(next(b for b in at.button if b.label == label).click().run())


def text(at: AppTest) -> str:
    kinds = ("title", "markdown", "caption", "error", "warning", "info", "success")
    return "\n".join(str(e.value) for k in kinds for e in at.get(k)).replace("\\", "")


def test_customer_pages_show_the_stored_records(ui: Api):
    order = ui.shop.order(status=OrderStatus.SHIPPED, tracking_number="TRK-900")
    ui.shop.order(ui.shop.other)  # someone else's must not appear
    me = sign_in(ui, ui.shop.customer.user_id)
    assert me.user["role"] == "CUSTOMER"

    dashboard = open_page("customer_dashboard", me)
    assert {m.label: m.value for m in dashboard.metric}["Total orders"] == "1"

    orders = open_page("orders", me)
    assert orders.dataframe[0].value["Order ID"].tolist() == [order.order_number]
    assert orders.dataframe[0].value["Payment"].tolist() == ["Successful"]
    check(orders.selectbox(key="order_choice").select(order.order_number).run())
    assert "TRK-900" in text(orders)

    payments = open_page("payments", me)
    assert len(payments.dataframe[0].value) == 1
    assert payments.dataframe[0].value["Order"].tolist() == [order.order_number]
    assert "You have not requested any refunds." in text(open_page("refunds", me))


def test_chat_runs_the_workflow_and_keeps_history(ui: Api):
    order = ui.shop.order(status=OrderStatus.SHIPPED, tracking_number="TRK-55")
    ui.expect("ORDER_TRACKING", order_number=order.order_number)
    ui.brain.reply = reply(f"{order.order_number} is on its way, tracking TRK-55.")
    me = sign_in(ui, ui.shop.customer.user_id)

    chat = open_page("chat", me)
    check(chat.chat_input[0].set_value(f"Where is {order.order_number}?").run())
    assert [m.name for m in chat.chat_message] == ["user", "assistant"]
    assert "TRK-55" in text(chat)
    conversation = chat.session_state["chat_conversation"]

    again = open_page("chat", me, chat_conversation=conversation)  # a later visit
    assert "TRK-55" in text(again) and len(again.chat_message) == 2
    assert again.selectbox(key="chat_select").value == conversation


def test_a_refund_from_chat_is_approved_on_the_dashboard(ui: Api):
    order = ui.shop.order()
    ui.expect("REFUND_REQUEST", order_number=order.order_number)
    me = sign_in(ui, ui.shop.customer.user_id)
    chat = open_page("chat", me)
    check(chat.chat_input[0].set_value(f"Refund {order.order_number}, it is broken").run())
    assert "needs to approve this request" in text(chat)

    agent = sign_in(ui, ui.shop.agent.id)
    queue = open_page("approvals", agent)
    (approval_id,) = [a["approval_id"] for a in ui.data(ui.get("/approvals/pending", ui.agent))["items"]]
    check(queue.selectbox(key="approval_choice").select(approval_id).run())
    queue.text_area(key=f"reason_{approval_id}").input("Photos checked")
    click(queue, "Approve")
    assert ui.shop.query(Refund)[0].status is RefundStatus.PENDING_APPROVAL  # not before confirming
    click(queue, "Yes, approve")
    assert "The customer's conversation was resumed." in text(queue)
    assert ui.shop.query(Refund)[0].status is RefundStatus.APPROVED
    assert "Nothing is waiting for a decision." in text(queue)

    history = open_page("chat", me, chat_conversation=chat.session_state["chat_conversation"])
    assert len(history.chat_message) == 3
    refunds = open_page("refunds", me).dataframe[0].value
    assert refunds["Status"].tolist() == ["Approved"] and refunds["Money returned"].tolist() == ["No"]


def test_a_refund_form_request_reaches_the_queue_and_is_rejected(ui: Api):
    order = ui.shop.order()
    me = sign_in(ui, ui.shop.customer.user_id)
    page = open_page("refunds", me)
    page.selectbox(key="refund_order_0").select(order.order_number)
    click(page, "Submit request")
    assert "No money has been returned yet." in text(page)
    assert ui.shop.query(Refund)[0].status is RefundStatus.PENDING_APPROVAL

    page.selectbox(key="refund_order_1").select(order.order_number)
    click(page, "Submit request")
    assert "already open" in text(page) and len(ui.shop.query(Refund)) == 1

    agent = sign_in(ui, ui.shop.agent.id)
    queue = open_page("approvals", agent)
    approval_id = ui.data(ui.get("/approvals/pending", ui.agent))["items"][0]["approval_id"]
    check(queue.selectbox(key="approval_choice").select(approval_id).run())
    queue.text_area(key=f"reason_{approval_id}").input("Used item")
    click(queue, "Reject")
    click(queue, "Yes, reject")
    assert ui.shop.query(Refund)[0].status is RefundStatus.REJECTED
    assert ui.data(ui.get(f"/approvals/{approval_id}", ui.agent))["status"] == EscalationStatus.REJECTED.value


def test_a_ticket_from_customer_to_agent_and_back(ui: Api):
    me = sign_in(ui, ui.shop.customer.user_id)
    mine = open_page("my_tickets", me)
    mine.text_input(key="ticket_subject_0").input("Late parcel")
    mine.text_area(key="ticket_description_0").input("It was due on Monday")
    click(mine, "Create ticket")
    number = ui.shop.query(SupportTicket)[0].ticket_number
    assert f"Ticket {number} was created." in text(mine)

    agent = sign_in(ui, ui.shop.agent.id)
    work = open_page("ticket_management", agent)
    check(work.selectbox(key="staff_ticket_choice").select(number).run())
    work.selectbox(key="update_priority_0").select("URGENT")
    work.selectbox(key="update_assign_0").select("me")
    click(work, "Save changes")
    stored = ui.shop.query(SupportTicket)[0]
    assert stored.priority is TicketPriority.URGENT and stored.assigned_agent_id == ui.shop.agent.id
    work.text_area(key="note_text_0").input("Courier lost it")
    click(work, "Add internal note")
    work.text_area(key="reply_text_0").input("We are sending a replacement")
    click(work, "Send to customer")
    work.text_area(key="escalate_text_0").input("Second complaint")
    click(work, "Escalate")
    assert "Courier lost it" in text(work)
    figures = {m.label: m.value for m in open_page("agent_dashboard", agent).metric}
    assert figures["Assigned to me"] == "1" and figures["Urgent"] == "1" and figures["Escalated"] == "1"

    seen = open_page("my_tickets", me, my_ticket_choice=number)
    assert "We are sending a replacement" in text(seen)
    assert "Courier lost it" not in text(seen)  # internal notes stay internal
    assert "escalated to our support team" in text(seen)


def test_the_administrator_manages_the_knowledge_base(ui: Api):
    admin = sign_in(ui, ui.shop.admin.id)
    base = open_page("knowledge_base", admin)
    base.file_uploader(key="kb_file_0").set_value(
        ("returns.txt", b"Returns are accepted within ten days of delivery.", "text/plain"))
    base.selectbox(key="kb_visibility_0").select(DocumentVisibility.PUBLIC.value)
    click(base, "Upload")
    assert "Document ingested: returns (1 passage, completed)." in text(base)
    assert base.dataframe[0].value["Name"].tolist() == ["returns"]

    base.text_input(key="kb_query").input("returns accepted within ten days")
    click(base, "Search")
    assert "ten days of delivery" in text(base)

    figures = {m.label: m.value for m in open_page("admin_dashboard", admin).metric}
    assert figures["Knowledge documents"] == "1"

    document = ui.data(ui.get("/knowledge-base/documents", ui.admin))["items"][0]["document_id"]
    check(base.selectbox(key="kb_choice").select(document).run())
    click(base, "Delete document")
    click(base, "Yes, delete")
    assert "The knowledge base is empty." in text(base)


def test_a_deactivated_user_is_signed_out(ui: Api):
    me = sign_in(ui, ui.shop.customer.user_id)
    ui.set_user(ui.shop.customer.user_id, is_active=False)
    page = AppTest.from_function(_script, kwargs={"module": "orders"}, default_timeout=APP_TIMEOUT)
    page.session_state[AUTH] = me
    page.run()
    assert AUTH not in page.session_state
