"""Customer dashboard, orders, payments, refunds and tickets."""

from __future__ import annotations

import httpx

from fake_backend import (
    CUSTOMER_USER,
    body,
    click,
    conversation,
    customer,
    fail,
    metrics,
    no_exception,
    ok,
    order,
    page,
    payment,
    refund,
    text,
    ticket,
    view,
)


def test_dashboard_counts_come_from_the_api(backend):
    backend.on("GET", "/customers/me", ok(customer()))
    backend.on("GET", "/customers/me/orders", page([order("ORD-1"), order("ORD-2", "DELIVERED")]))
    backend.on("GET", "/customers/me/tickets",
               page([ticket("TCK-1"), ticket("TCK-2", "CLOSED"), ticket("TCK-3", "ESCALATED")]))
    backend.on("GET", "/refunds", lambda r: page([], total={"REQUESTED": 1, "PENDING_APPROVAL": 2}
                                                  [r.url.params["status"]]))
    backend.on("GET", "/conversations", page([conversation()]))
    at = view("customer_dashboard", CUSTOMER_USER)
    no_exception(at)
    assert metrics(at) == {"Total orders": "2", "Pending orders": "1", "Open support tickets": "2",
                           "Pending refunds": "3"}
    assert list(at.dataframe[0].value["Order ID"]) == ["ORD-1", "ORD-2"]
    assert "Late parcel" in text(at) and "c***@example.com" in text(at)

    before = len(backend.requests)
    at.run()
    assert len(backend.requests) == before  # cached between reruns
    click(at, "Refresh")
    assert len(backend.requests) > before


def test_dashboard_empty_and_error_states(backend):
    backend.on("GET", "/customers/me", ok(customer()))
    for path in ("/customers/me/orders", "/customers/me/tickets", "/refunds", "/conversations"):
        backend.on("GET", path, page([]))
    at = view("customer_dashboard", CUSTOMER_USER)
    assert "You have no orders yet." in text(at) and "No conversations yet" in text(at)
    backend.on("GET", "/customers/me/orders", fail(503, "SERVICE_UNAVAILABLE", "The service is unavailable"))
    at = view("customer_dashboard", CUSTOMER_USER)
    assert "The service is unavailable" in text(at) and not at.metric


def test_orders_show_payment_status_and_details(backend):
    backend.on("GET", "/customers/me/orders", page([order("ORD-1"), order("ORD-2", currency=None)]))
    backend.on("GET", "/customers/me/payments", page([payment("ORD-1", "FAILED")]))
    backend.on("GET", "/orders/ORD-2", ok(order("ORD-2", currency=None) | {
        "tracking_number": None, "estimated_delivery": None, "delivered_at": None,
        "shipping_address": "1 Test Road",
        "items": [{"product_name": "Earbuds", "quantity": 2, "unit_price": "749.50"}],
    }))
    at = view("orders", CUSTOMER_USER)
    table = at.dataframe[0].value
    assert list(table["Payment"]) == ["Failed", "No payment record"]
    at.selectbox(key="order_choice").select("ORD-2").run()
    no_exception(at)
    assert at.dataframe[1].value["Item"].tolist() == ["Earbuds"]
    # missing information is said to be missing, never estimated
    assert "Tracking number:** Not available" in text(at)
    assert "No payment record for this order." in text(at)


def test_payments_are_listed_masked(backend):
    backend.on("GET", "/customers/me/payments",
               page([payment("ORD-1"), payment("ORD-2", "REFUNDED"), payment("ORD-3", "PENDING")]))
    at = view("payments", CUSTOMER_USER)
    table = at.dataframe[0].value
    assert table["Status"].tolist() == ["Successful", "Refunded", "Pending"]
    assert set(table["Method"]) == {"CARD ****1111"}
    backend.on("GET", "/customers/me/payments", page([]))
    assert "no payment records" in text(view("payments", CUSTOMER_USER))


def _refund_page(backend):
    backend.on("GET", "/refunds", page([refund()]))
    backend.on("GET", "/customers/me/orders", page([order("ORD-1")]))
    at = view("refunds", CUSTOMER_USER)
    at.selectbox(key="refund_order_0").select("ORD-1")
    at.text_area(key="refund_text_0").input("It does not charge")
    return at


def test_refund_history_never_claims_money_was_returned(backend):
    backend.on("GET", "/refunds", page([refund("RFD-1", "APPROVED", decided_at="2026-11-26T10:00:00+05:30")]))
    backend.on("GET", "/customers/me/orders", page([order()]))
    table = view("refunds", CUSTOMER_USER).dataframe[0].value
    assert table["Status"].tolist() == ["Approved"] and table["Money returned"].tolist() == ["No"]


def test_refund_request_sends_what_was_entered_once(backend):
    backend.on("POST", "/refunds", ok(
        {"created": True, "refund": refund(), "ticket_number": "TCK-9"},
        "Refund request recorded. No money has been returned yet.", 201))
    at = _refund_page(backend)
    at.number_input(key="refund_amount_0").set_value(500.0)
    click(at, "Submit request")
    no_exception(at)
    (sent,) = backend.sent("POST", "/refunds")
    assert body(sent) == {"order_number": "ORD-1", "reason_code": "DEFECTIVE_ITEM",
                          "reason_text": "It does not charge", "amount": "500.00"}
    assert len(sent.headers["Idempotency-Key"]) >= 8
    assert "No money has been returned yet. Request RFD-1: waiting for approval. Ticket TCK-9." in text(at)
    assert at.selectbox(key="refund_order_1").value is None  # form emptied
    at.run()
    assert len(backend.sent("POST", "/refunds")) == 1


def test_refund_refusal_shows_the_backend_reason(backend):
    backend.on("POST", "/refunds", fail(409, "REFUND_NOT_ALLOWED", "The refund window has passed",
                                        [{"code": "WINDOW", "message": "The refund window has passed"}]))
    at = click(_refund_page(backend), "Submit request")
    assert "The refund window has passed." in text(at)


def test_retrying_after_a_timeout_reuses_the_idempotency_key(backend):
    def slow(_):
        raise httpx.ReadTimeout("slow")

    backend.on("POST", "/refunds", slow)
    at = click(_refund_page(backend), "Submit request")
    assert "safe to submit the same request again" in text(at)
    backend.on("POST", "/refunds", ok({"created": False, "refund": refund(), "ticket_number": None},
                                      "This request was already received"))
    click(at, "Submit request")
    first, second = backend.sent("POST", "/refunds")
    assert first.headers["Idempotency-Key"] == second.headers["Idempotency-Key"]
    assert "This request was already received." in text(at)


def test_refund_needs_an_order(backend):
    at = _refund_page(backend)
    at.selectbox(key="refund_order_0").set_value(None)
    click(at, "Submit request")
    assert "Choose the order" in text(at) and not backend.sent("POST", "/refunds")


def _ticket_page(backend, status="OPEN", events=()):
    backend.on("GET", "/customers/me/tickets", page([ticket("TCK-1", status)]))
    backend.on("GET", "/tickets/TCK-1", ok({"ticket": ticket("TCK-1", status), "history": list(events)}))
    at = view("my_tickets", CUSTOMER_USER)
    at.selectbox(key="my_ticket_choice").select("TCK-1").run()
    no_exception(at)
    return at


def test_ticket_history_reply_and_escalation_status(backend):
    event = {"type": "STAFF_REPLY", "by": "SUPPORT_AGENT", "message": "We are checking",
             "old_value": None, "new_value": None, "at": "2026-12-01T11:00:00+05:30"}
    backend.on("POST", "/tickets/TCK-1/messages", ok({}, status=201))
    at = _ticket_page(backend, "ESCALATED", [event])
    assert "We are checking" in text(at) and "escalated to our support team" in text(at)
    assert "Internal note" not in text(at) and not [b for b in at.button if "internal" in b.label.lower()]
    at.text_area(key="ticket_reply_0").input("Thank you")
    click(at, "Send message")
    assert body(backend.sent("POST", "/tickets/TCK-1/messages")[0]) == {"body": "Thank you", "internal": False}
    assert "Your message was added." in text(at)


def test_a_closed_ticket_takes_no_reply(backend):
    at = _ticket_page(backend, "CLOSED")
    assert "This ticket is closed" in text(at)
    assert "Send message" not in [b.label for b in at.button]


def test_creating_a_ticket(backend):
    backend.on("GET", "/customers/me/tickets", page([]))
    backend.on("POST", "/tickets", ok(ticket("TCK-7"), "Ticket created", 201))
    at = view("my_tickets", CUSTOMER_USER)
    assert "You have no support tickets." in text(at)
    click(at, "Create ticket")
    assert "Enter a subject and a description." in text(at)
    at.text_input(key="ticket_subject_0").input("Late parcel")
    at.text_area(key="ticket_description_0").input("It was due Monday")
    click(at, "Create ticket")
    assert body(backend.sent("POST", "/tickets")[0]) == {
        "subject": "Late parcel", "description": "It was due Monday", "category": "OTHER"}
    assert "Ticket TCK-7 was created." in text(at)
