"""Every API operation against every role, and one customer against another's records."""

from __future__ import annotations

import uuid

import pytest

from app.core.authorization import Actor
from app.models import AuditLog, Conversation, EscalationRequest, OrderStatus, Refund, RefundStatus, SupportTicket

STAFF = {
    "get /approvals/pending", "get /approvals/{approval_id}", "post /approvals/{approval_id}/approve",
    "post /approvals/{approval_id}/reject", "get /customers/{customer_id}", "get /knowledge-base/documents",
    "get /knowledge-base/documents/{document_id}", "post /knowledge-base/search",
    "post /refunds/{refund_id}/approve", "post /refunds/{refund_id}/reject", "patch /tickets/{ticket_id}",
}
ADMIN = {"post /knowledge-base/documents", "delete /knowledge-base/documents/{document_id}"}
CUSTOMER = {
    "post /chat", "post /conversations", "get /customers/me", "get /customers/me/orders",
    "get /customers/me/payments", "get /customers/me/tickets", "post /refunds",
}
ANY_SIGNED_IN = {
    "get /auth/me", "post /auth/password", "get /conversations", "get /conversations/{conversation_id}",
    "get /conversations/{conversation_id}/messages", "delete /conversations/{conversation_id}",
    "get /orders/{order_id}", "get /payments/{payment_id}", "get /refunds", "get /refunds/{refund_id}",
    "post /tickets", "get /tickets", "get /tickets/{ticket_id}", "post /tickets/{ticket_id}/messages",
    "post /tickets/{ticket_id}/escalate",
}


def _url(path: str) -> str:
    for name in ("conversation_id", "customer_id", "approval_id", "document_id"):
        path = path.replace(f"{{{name}}}", str(uuid.uuid4()))
    for name, value in (("order_id", "ORD-1X"), ("payment_id", "PAY-1X"), ("refund_id", "RFD-1X"),
                        ("ticket_id", "TCK-1X")):
        path = path.replace(f"{{{name}}}", value)
    return path


def _operations(api) -> list[str]:
    spec = api.client.get("/openapi.json").json()
    return [
        f"{method} {path.removeprefix('/api/v1')}"
        for path, methods in spec["paths"].items()
        if path.startswith("/api/v1") and not path.endswith("/auth/login")
        for method in methods
    ]


def test_every_operation_has_a_declared_audience(api) -> None:
    """A new route must be added to one of the lists above, so it cannot ship unreviewed."""
    assert set(_operations(api)) == STAFF | ADMIN | CUSTOMER | ANY_SIGNED_IN


@pytest.mark.parametrize(
    ("role", "forbidden"),
    [("me", STAFF | ADMIN), ("agent", ADMIN | CUSTOMER), ("admin", CUSTOMER)],
    ids=["customer", "support_agent", "administrator"],
)
def test_role_cannot_use_operations_of_another_audience(api, role: str, forbidden: set[str]) -> None:
    allowed = {}
    for operation in sorted(forbidden):
        method, path = operation.split(" ")
        response = api.client.request(
            method.upper(), "/api/v1" + _url(path), json={}, headers=getattr(api, role)
        )
        if response.status_code != 403:
            allowed[operation] = response.status_code
    assert allowed == {}


def test_a_customer_cannot_read_or_change_another_customers_records(api) -> None:
    order = api.shop.order()
    refund = api.data(api.refund(order.order_number), 201)["refund"]["refund_number"]
    ticket = api.data(api.post("/tickets", json={
        "subject": "Lamp", "description": "Private details", "category": "ORDER"}), 201)["ticket_number"]
    conversation = api.data(api.post("/conversations", json={"title": "Private"}), 201)["conversation_id"]
    payment = api.data(api.get("/customers/me/payments"))["items"][0]["transaction_reference"]
    before = len(api.shop.query(Refund)), len(api.shop.query(EscalationRequest))

    attempts = [
        ("get", f"/orders/{order.order_number}", None),
        ("get", f"/orders/{order.id}", None),
        ("get", f"/payments/{payment}", None),
        ("get", f"/refunds/{refund}", None),
        ("get", f"/tickets/{ticket}", None),
        ("post", f"/tickets/{ticket}/messages", {"body": "let me in"}),
        ("post", f"/tickets/{ticket}/escalate", {"reason": "let me in"}),
        ("get", f"/conversations/{conversation}", None),
        ("get", f"/conversations/{conversation}/messages", None),
        ("delete", f"/conversations/{conversation}", None),
    ]
    for method, path, body in attempts:
        response = api.client.request(method.upper(), f"/api/v1{path}", json=body, headers=api.stranger)
        assert response.status_code == 404, f"{method} {path}: {response.status_code}"
        assert "Private" not in response.text

    refused = api.refund(order.order_number, key="stranger-key-01", who=api.stranger)
    assert refused.status_code == 404
    assert api.data(api.get("/refunds", api.stranger))["total"] == 0
    assert api.data(api.get("/tickets", api.stranger))["total"] == 0
    assert (len(api.shop.query(Refund)), len(api.shop.query(EscalationRequest))) == before
    assert api.shop.query(Conversation, id=uuid.UUID(conversation))[0].archived_at is None


def test_listing_filters_cannot_widen_a_customers_view(api) -> None:
    api.post("/tickets", json={"subject": "Mine", "description": "d", "category": "ORDER"})
    for path in (f"/tickets?customer_id={api.shop.customer.id}",
                 f"/refunds?customer_id={api.shop.customer.id}",
                 f"/conversations?customer_id={api.shop.customer.id}"):
        response = api.get(path, api.stranger)
        assert response.status_code == 403 or api.data(response)["total"] == 0, path


@pytest.mark.parametrize("field", ["role", "customer_id", "user_id", "priority", "status", "is_internal"])
def test_privileged_fields_in_a_request_are_refused(api, field: str) -> None:
    body = {"subject": "s", "description": "d", "category": "ORDER", field: "ADMIN"}
    assert api.post("/tickets", json=body).status_code == 422
    assert not api.shop.query(SupportTicket)


# ------------------------------------------------------------- tool permissions
def test_the_tools_themselves_refuse_a_customer_privileged_actions(shop) -> None:
    """The agents act as the customer, so this is what a manipulated agent could reach."""
    order = shop.order()
    refund = shop.tools.refunds.request_refund(shop.me, order.order_number, idempotency_key="perm-1").unwrap()
    number = refund["refund"]["refund_number"]
    ticket = shop.tools.tickets.create_ticket(
        shop.me, customer_id=shop.customer.id, subject="s", description="d", category="ORDER"
    ).unwrap()["ticket_number"]

    refused = [
        shop.tools.refunds.change_status(shop.me, number, "APPROVED"),
        shop.tools.orders.update_status(shop.me, OrderStatus.CANCELLED, order_number=order.order_number),
        shop.tools.tickets.update_status(shop.me, ticket, "RESOLVED"),
        shop.tools.tickets.update_priority(shop.me, ticket, "CRITICAL"),
        shop.tools.tickets.assign(shop.me, ticket, shop.agent.id),
        shop.tools.tickets.add_internal_note(shop.me, ticket, "note"),
        shop.tools.approvals.list_pending(shop.me),
        shop.tools.customers.find_by_email(shop.me, "someone@example.com"),
        shop.tools.customers.get_profile(shop.me, shop.other.id),
        shop.tools.customers.get_order_history(shop.me, shop.other.id),
        shop.tools.payments.list_payments(shop.me, shop.other.id),
    ]
    assert not any(result.ok for result in refused), [r for r in refused if r.ok]
    assert shop.query(Refund)[0].status is RefundStatus.PENDING_APPROVAL
    assert shop.query(AuditLog)  # attempts and changes are recorded


def test_a_forged_staff_actor_is_checked_against_the_database(shop) -> None:
    order = shop.order()
    refund = shop.tools.refunds.request_refund(shop.me, order.order_number, idempotency_key="perm-2").unwrap()
    forged = Actor.staff(shop.customer.user_id)  # a customer's account claiming to be staff
    assert not shop.tools.refunds.change_status(forged, refund["refund"]["refund_number"], "APPROVED").ok
    assert shop.query(Refund)[0].status is RefundStatus.PENDING_APPROVAL
