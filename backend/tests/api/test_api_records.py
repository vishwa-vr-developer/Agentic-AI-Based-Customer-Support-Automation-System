"""Customer, order, payment, ticket, conversation and refund endpoints."""

from __future__ import annotations

import uuid
from decimal import Decimal

from app.models import (
    Conversation,
    EscalationRequest,
    Message,
    OrderStatus,
    PaymentStatus,
    Refund,
    RefundStatus,
    SupportTicket,
    TicketStatus,
)
from tests.fixtures.api_fakes import Api


# ----------------------------------------------------------- customers, orders
def test_profile_shows_only_the_callers_own_masked_data(api: Api):
    me = api.data(api.get("/customers/me"))
    assert me["customer_id"] == str(api.shop.customer.id) and "***" in me["email"]
    assert "hashed_password" not in str(me) and "account_active" not in me
    looked_up = api.data(api.get(f"/customers/{api.shop.customer.id}", api.agent))
    assert "***" not in looked_up["email"] and looked_up["account_active"] is True
    assert api.get(f"/customers/{uuid.uuid4()}", api.agent).status_code == 404


def test_order_by_id_or_number_with_stored_values_only(api: Api):
    order = api.shop.order(status=OrderStatus.SHIPPED, tracking_number="TRK-9")
    for ref in (order.order_number, str(order.id)):
        found = api.data(api.get(f"/orders/{ref}"))
        assert found["order_id"] == str(order.id) and found["tracking_number"] == "TRK-9"
        assert found["estimated_delivery"] is None and found["delivered_at"] is None
        assert found["status"] == "SHIPPED" and Decimal(found["total_amount"]) == Decimal("100")
        assert found["items"][0]["quantity"] == 1
    assert api.data(api.get(f"/orders/{order.id}", api.agent))["order_number"] == order.order_number


def test_another_customers_records_are_not_found(api: Api):
    order = api.shop.order(api.shop.other, tracking_number="TRK-PRIVATE")
    payment_id = api.data(api.get(f"/payments/{_payment_ref(api, order)}", api.stranger))["payment_id"]
    for path in (f"/orders/{order.id}", f"/orders/{order.order_number}", f"/payments/{payment_id}"):
        response = api.get(path)
        assert response.status_code == 404 and "TRK-PRIVATE" not in response.text
    assert api.data(api.get("/customers/me/orders"))["total"] == 0


def _payment_ref(api: Api, order) -> str:
    from app.models import Payment

    return api.shop.query(Payment, order_id=order.id)[0].payment_reference


def test_payment_is_masked_and_risk_is_internal(api: Api):
    order = api.shop.order(payments=(PaymentStatus.COMPLETED, PaymentStatus.COMPLETED))
    reference = _payment_ref(api, order)
    mine = api.data(api.get(f"/payments/{reference}"))
    assert mine["outcome"] == "SUCCESSFUL" and mine["order_id"] == str(order.id)
    assert "risk_flags" not in mine
    staff = api.data(api.get(f"/payments/{mine['payment_id']}", api.agent))
    assert staff["risk_flags"] == ["POSSIBLE_DUPLICATE_CHARGE"]
    assert api.get("/payments/NOPE-123").status_code == 404
    assert api.get("/payments/..%2f..").status_code in (404, 422)


def test_order_pagination_and_sorting(api: Api):
    numbers = [api.shop.order().order_number for _ in range(5)]
    first = api.data(api.get("/customers/me/orders?page_size=2"))
    last = api.data(api.get("/customers/me/orders?page_size=2&page=3"))
    assert first["total"] == 5 and len(first["items"]) == 2 and len(last["items"]) == 1
    everything = api.data(api.get("/customers/me/orders?page_size=100&order=asc"))["items"]
    newest = api.data(api.get("/customers/me/orders?page_size=100"))["items"]
    assert [o["order_number"] for o in everything] == [o["order_number"] for o in reversed(newest)]
    assert {o["order_number"] for o in everything} == set(numbers)
    for bad in ("page=0", "page_size=101", "order=sideways"):
        assert api.get(f"/customers/me/orders?{bad}").status_code == 422


# --------------------------------------------------------------------- tickets
def new_ticket(api: Api, **body) -> dict:
    body = {"subject": "Late parcel", "description": "Not here yet", "category": "ORDER"} | body
    return api.data(api.post("/tickets", json=body), 201)


def test_ticket_lifecycle_and_visibility(api: Api):
    ticket = new_ticket(api, priority="URGENT")
    assert ticket["priority"] == "MEDIUM" and "customer_id" not in ticket  # category rule, not the client
    url = f"/tickets/{ticket['ticket_id']}"

    patched = api.client.patch(
        f"/api/v1{url}", headers=api.agent,
        json={"status": "IN_PROGRESS", "priority": "HIGH", "auto_assign": True, "note": "courier delay"},
    )
    assert api.data(patched)["status"] == "IN_PROGRESS" and patched.json()["data"]["assigned_agent_id"]

    note = {"body": "secret internal remark", "internal": True}
    api.data(api.post(f"{url}/messages", api.agent, json=note), 201)
    assert api.post(f"{url}/messages", json=note).status_code == 403
    api.data(api.post(f"{url}/messages", json={"body": "any news?"}), 201)

    mine = api.data(api.get(url))
    text = str(mine)
    assert "any news?" in text and "secret internal remark" not in text and "courier delay" not in text
    staff = api.data(api.get(url, api.agent))
    assert "secret internal remark" in str(staff)
    assert {e["by"] for e in staff["history"]} >= {"CUSTOMER", "SUPPORT_AGENT"}

    assert api.get(url, api.stranger).status_code == 404
    assert api.post(f"{url}/messages", api.stranger, json={"body": "hi"}).status_code == 404
    assert api.post(f"{url}/escalate", api.stranger, json={"reason": "x"}).status_code == 404


def test_ticket_update_is_all_or_nothing(api: Api):
    ticket = new_ticket(api)
    url = f"/api/v1/tickets/{ticket['ticket_number']}"
    api.data(api.client.patch(url, headers=api.agent, json={"status": "CLOSED"}))
    refused = api.client.patch(url, headers=api.agent, json={"status": "OPEN"})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "CONFLICT"
    other = new_ticket(api)
    mixed = api.client.patch(
        f"/api/v1/tickets/{other['ticket_id']}", headers=api.agent,
        json={"priority": "URGENT", "assigned_agent_id": str(uuid.uuid4())},
    )
    assert mixed.status_code == 422
    assert api.shop.query(SupportTicket, ticket_number=other["ticket_number"])[0].priority.value == "MEDIUM"
    empty = api.client.patch(url, headers=api.agent, json={})
    assert empty.status_code == 422


def test_ticket_creation_rules_and_listing(api: Api):
    forged = api.post("/tickets", json={
        "subject": "s", "description": "d", "customer_id": str(api.shop.other.id)})
    assert forged.status_code == 403 and not api.shop.query(SupportTicket)
    assert api.post("/tickets", api.agent, json={"subject": "s", "description": "d"}).status_code == 422
    mine = new_ticket(api)
    api.data(api.post("/tickets", api.agent, json={
        "subject": "s", "description": "d", "customer_id": str(api.shop.other.id)}), 201)
    assert [t["ticket_number"] for t in api.data(api.get("/tickets"))["items"]] == [mine["ticket_number"]]
    assert api.data(api.get("/customers/me/tickets"))["total"] == 1
    assert api.data(api.get("/tickets", api.agent))["total"] == 2
    assert api.data(api.get(f"/tickets?customer_id={api.shop.other.id}", api.agent))["total"] == 1
    assert api.data(api.get("/tickets?status=CLOSED", api.agent))["total"] == 0
    assert api.get(f"/tickets?customer_id={api.shop.other.id}").status_code == 403


def test_escalation_is_idempotent_and_hides_internal_reason(api: Api):
    ticket = new_ticket(api)
    url = f"/tickets/{ticket['ticket_id']}/escalate"
    first = api.data(api.post(url, json={"reason": "still waiting", "priority": "LOW"}))
    assert first["priority"] == "HIGH" and "reason" not in first
    again = api.data(api.post(url, json={"reason": "hello?"}))
    assert again["escalation_id"] == first["escalation_id"]
    stored = api.shop.query(SupportTicket, ticket_number=ticket["ticket_number"])[0]
    assert stored.status is TicketStatus.ESCALATED


# --------------------------------------------------------------- conversations
def test_conversations_are_private_paginated_and_soft_deleted(api: Api):
    ids = [api.data(api.post("/conversations", json={"title": f"Chat {i}"}), 201)["conversation_id"]
           for i in range(3)]
    listed = api.data(api.get("/conversations?page_size=2"))
    assert listed["total"] == 3 and len(listed["items"]) == 2
    assert api.data(api.get("/conversations", api.stranger))["total"] == 0
    for path in (f"/conversations/{ids[0]}", f"/conversations/{ids[0]}/messages"):
        assert api.get(path, api.stranger).status_code == 404
    assert api.client.delete(f"/api/v1/conversations/{ids[0]}", headers=api.stranger).status_code == 404
    assert api.client.delete(f"/api/v1/conversations/{ids[0]}", headers=api.agent).status_code == 403

    api.chat("hello", ids[0])
    api.data(api.client.delete(f"/api/v1/conversations/{ids[0]}", headers=api.me))
    assert api.get(f"/conversations/{ids[0]}").status_code == 404
    assert api.chat("are you there?", ids[0]).status_code == 404
    assert api.data(api.get("/conversations"))["total"] == 2
    # Nothing was destroyed.
    stored = api.shop.query(Conversation, id=uuid.UUID(ids[0]))[0]
    assert stored.archived_at is not None
    assert len(api.shop.query(Message, conversation_id=stored.id)) == 2
    seen_by_staff = api.data(api.get(f"/conversations?include_archived=true&customer_id={api.shop.customer.id}", api.agent))
    assert seen_by_staff["total"] == 3


def test_bad_identifiers_are_validation_errors(api: Api):
    assert api.get("/conversations/not-a-uuid").status_code == 422
    assert api.get(f"/conversations/{uuid.uuid4()}").status_code == 404
    assert api.get("/orders/'%20OR%201=1").status_code in (404, 422)


# --------------------------------------------------------------------- refunds
def test_refund_request_waits_for_a_human(api: Api):
    order = api.shop.order()
    response = api.refund(order.order_number, reason_text="It is broken")
    data = api.data(response, 201)
    refund = data["refund"]
    assert refund["status"] == "PENDING_APPROVAL" and refund["money_returned"] is False
    assert data["ticket_number"] and "evaluation" not in refund and "review" not in response.text
    escalation = api.shop.query(EscalationRequest)[0]
    assert escalation.requires_approval and api.shop.query(Refund)[0].escalation_id == escalation.id
    assert api.data(api.get(f"/refunds/{refund['refund_id']}"))["status"] == "PENDING_APPROVAL"
    assert api.get(f"/refunds/{refund['refund_number']}", api.stranger).status_code == 404
    assert api.data(api.get("/refunds"))["total"] == 1
    assert api.data(api.get("/refunds", api.stranger))["total"] == 0
    for action in ("approve", "reject"):  # never by the customer
        assert api.post(f"/refunds/{refund['refund_id']}/{action}", json={"reason": "me"}).status_code == 403


def test_duplicate_refunds_are_prevented(api: Api):
    order = api.shop.order()
    first = api.data(api.refund(order.order_number), 201)
    replay = api.data(api.refund(order.order_number), 200)
    assert replay["created"] is False
    assert replay["refund"]["refund_number"] == first["refund"]["refund_number"]
    second = api.refund(order.order_number, key="a-different-key")
    assert second.status_code == 409 and second.json()["error"]["code"] == "REFUND_NOT_ALLOWED"
    assert second.json()["error"]["details"][0]["code"] == "REFUND_ALREADY_OPEN"
    reused = api.refund(api.shop.order().order_number)  # same key, another order
    assert reused.status_code == 409
    assert len(api.shop.query(Refund)) == 1 and len(api.shop.query(EscalationRequest)) == 1


def test_refund_validation_ownership_and_rules(api: Api):
    order = api.shop.order()
    no_key = api.post("/refunds", json={"order_number": order.order_number})
    assert no_key.status_code == 422
    assert api.refund(api.shop.order(api.shop.other).order_number).status_code == 404
    assert api.refund(order.order_number, amount="500.00").status_code == 409
    assert api.refund(order.order_number, amount="-1").status_code == 422
    assert api.refund(order.order_number, reason_code="BECAUSE").status_code == 422
    assert api.refund(order.order_number, status="APPROVED").status_code == 422  # unknown field
    unpaid = api.shop.order(payments=(PaymentStatus.FAILED,))
    assert api.refund(unpaid.order_number, key="unpaid-order-key").status_code == 409
    assert not api.shop.query(Refund)


def test_unconfirmed_payment_goes_to_a_manual_check(api: Api):
    order = api.shop.order(payments=(PaymentStatus.PENDING,))
    data = api.data(api.refund(order.order_number), 202)
    assert data["refund"] is None and data["ticket_number"]
    assert api.data(api.refund(order.order_number), 202)["ticket_number"] == data["ticket_number"]
    assert not api.shop.query(Refund)
    assert api.shop.query(EscalationRequest)[0].requires_approval is False


def test_staff_decide_a_refund_once(api: Api):
    refund = api.data(api.refund(api.shop.order().order_number), 201)["refund"]
    url = f"/refunds/{refund['refund_number']}"
    assert api.post(f"{url}/approve", api.agent, json={}).status_code == 422  # a reason is required
    decided = api.data(api.post(f"{url}/approve", api.agent, json={"reason": "photos checked"}))
    assert decided["refund"]["status"] == "APPROVED" and decided["refund"]["money_returned"] is False
    assert decided["refund"]["decision_notes"] == "photos checked" and decided["refund"]["decided_at"]
    assert decided["workflow"] == {"resumed": False, "status": "not_applicable"}
    stored, escalation = api.shop.query(Refund)[0], api.shop.query(EscalationRequest)[0]
    assert stored.decided_by_id == escalation.decided_by_id == api.shop.agent.id
    assert stored.completed_at is None
    for action in ("approve", "reject"):
        assert api.post(f"{url}/{action}", api.agent, json={"reason": "again"}).status_code == 409
    assert api.shop.query(Refund)[0].status is RefundStatus.APPROVED


def test_rejection_is_recorded(api: Api):
    refund = api.data(api.refund(api.shop.order().order_number), 201)["refund"]
    decided = api.data(api.post(
        f"/refunds/{refund['refund_id']}/reject", api.admin, json={"reason": "used item"}))
    assert decided["refund"]["status"] == "REJECTED"
    assert api.shop.query(Refund)[0].decided_by_id == api.shop.admin.id


def test_a_customer_lists_only_their_own_payments_masked(api: Api):
    first = api.shop.order(payments=(PaymentStatus.FAILED, PaymentStatus.COMPLETED))
    api.shop.order(payments=(PaymentStatus.PENDING,))
    api.shop.order(api.shop.other)

    page = api.data(api.get("/customers/me/payments", params={"page_size": 2}))
    assert page["total"] == 3 and len(page["items"]) == 2
    everything = api.data(api.get("/customers/me/payments"))["items"]
    assert {p["outcome"] for p in everything} == {"FAILED", "SUCCESSFUL", "PENDING"}
    assert all("risk_flags" not in p and p["payment_id"] and p["order_id"] for p in everything)
    assert str(first.id) in {p["order_id"] for p in everything}
    assert api.data(api.get("/customers/me/payments", api.stranger))["total"] == 1
    assert api.get("/customers/me/payments", api.agent).status_code == 403
    assert api.client.get("/api/v1/customers/me/payments").status_code == 401


def test_the_ticket_change_date_is_for_staff(api: Api):
    api.data(api.post("/tickets", json={"subject": "Late", "description": "Still waiting"}), 201)
    mine = api.data(api.get("/tickets"))["items"][0]
    staff = api.data(api.get("/tickets", api.agent))["items"][0]
    assert "updated_at" not in mine and staff["updated_at"]
    changed = api.data(api.client.patch(
        f"/api/v1/tickets/{staff['ticket_number']}", headers=api.agent, json={"priority": "URGENT"}
    ))
    assert changed["updated_at"] >= staff["updated_at"]
