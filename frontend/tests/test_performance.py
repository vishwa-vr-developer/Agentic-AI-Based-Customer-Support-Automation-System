"""How often the pages call the backend. Streamlit reruns a page on every interaction."""

from __future__ import annotations

import pytest

from fake_backend import (
    ADMIN_USER,
    AGENT_USER,
    CUSTOMER_USER,
    conversation,
    customer,
    no_exception,
    ok,
    order,
    page,
    payment,
    refund,
    staff_ticket,
    view,
)


def _records(backend) -> None:
    backend.on("GET", "/customers/me", ok(customer()))
    backend.on("GET", "/customers/me/orders", page([order("ORD-1")]))
    backend.on("GET", "/customers/me/payments", page([payment("ORD-1")]))
    backend.on("GET", "/customers/me/tickets", page([]))
    backend.on("GET", "/orders/ORD-1", ok(order("ORD-1") | {
        "tracking_number": None, "estimated_delivery": None, "delivered_at": None,
        "shipping_address": "1 Test Road", "items": [],
    }))
    backend.on("GET", "/refunds", page([refund()]))
    backend.on("GET", "/conversations", page([conversation()]))
    backend.on("GET", "/tickets", page([staff_ticket()]))
    backend.on("GET", "/approvals/pending", page([]))
    backend.on("GET", "/knowledge-base/documents", page([]))
    backend.on("GET", "/health", ok({"status": "ok", "checks": {}}))


@pytest.mark.parametrize(
    ("module", "user", "most"),
    [
        ("customer_dashboard", CUSTOMER_USER, 6),
        ("orders", CUSTOMER_USER, 3),
        ("payments", CUSTOMER_USER, 1),
        ("agent_dashboard", AGENT_USER, 2),
        ("admin_dashboard", ADMIN_USER, 9),
    ],
)
def test_a_page_loads_with_few_calls_and_none_on_a_rerun(backend, module, user, most):
    _records(backend)
    at = view(module, user)
    no_exception(at)
    first = len(backend.requests)
    assert 1 <= first <= most, [r.url.path for r in backend.requests]
    at.run()
    assert len(backend.requests) == first, "a rerun fetched again"


def test_turning_the_orders_page_does_not_refetch_the_payment_history(backend):
    _records(backend)
    backend.on("GET", "/customers/me/orders", page([order("ORD-1")], total=25))
    at = view("orders", CUSTOMER_USER)
    at.session_state["orders_page"] = 2  # what the pager does
    at.run()
    no_exception(at)
    assert len(backend.sent("GET", "/customers/me/orders")) == 2
    assert len(backend.sent("GET", "/customers/me/payments")) == 1
