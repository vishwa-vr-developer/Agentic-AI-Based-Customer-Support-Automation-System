"""A stand-in for the FastAPI backend, and helpers to drive pages with ``AppTest``.

The response shapes follow ``backend/app/schemas/api.py``. Used by tests only.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from streamlit.testing.v1 import AppTest

from auth.session import AUTH, Auth

APP = str(Path(__file__).resolve().parent.parent / "app.py")
TIMEOUT = 60

CUSTOMER_USER = {"user_id": "u-cust", "email": "customer@example.com", "full_name": "Test Customer",
                 "role": "CUSTOMER", "customer_id": "c-1"}
AGENT_USER = {"user_id": "11111111-aaaa", "email": "agent@example.com", "full_name": "Test Agent",
              "role": "SUPPORT_AGENT", "customer_id": None}
ADMIN_USER = {"user_id": "22222222-bbbb", "email": "admin@example.com", "full_name": "Test Admin",
              "role": "ADMIN", "customer_id": None}


# ------------------------------------------------------------------- responses
def ok(data: Any, message: str = "Request processed successfully", status: int = 200) -> httpx.Response:
    return httpx.Response(status, json={"success": True, "message": message, "data": data, "error": None})


def fail(status: int, code: str, message: str, details: Any = None, headers: dict | None = None):
    return httpx.Response(status, headers=headers, json={
        "success": False, "message": message, "data": None, "error": {"code": code, "details": details},
    })


def page(items: list, total: int | None = None) -> httpx.Response:
    return ok({"items": items, "total": len(items) if total is None else total, "page": 1, "page_size": 20})


Handler = Callable[[httpx.Request], httpx.Response]


@dataclass
class FakeBackend:
    routes: list[tuple[str, re.Pattern, Handler]] = field(default_factory=list)
    requests: list[httpx.Request] = field(default_factory=list)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def on(self, method: str, path: str, response: httpx.Response | Handler) -> None:
        """``path`` is a regular expression without the ``/api/v1`` prefix. Latest wins."""
        handler = response if callable(response) else (lambda _, r=response: r)
        prefix = "" if path.startswith("/health") else "/api/v1"
        self.routes.insert(0, (method, re.compile(f"^{prefix}{path}$"), handler))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        for method, pattern, handler in self.routes:
            if method == request.method and pattern.match(request.url.path):
                return handler(request)
        return fail(404, "RESOURCE_NOT_FOUND", "Not found")

    def sent(self, method: str, path: str) -> list[httpx.Request]:
        pattern = re.compile(f"^/api/v1{path}$")
        return [r for r in self.requests if r.method == method and pattern.match(r.url.path)]


def body(request: httpx.Request) -> Any:
    return json.loads(request.content)


# --------------------------------------------------------------------- records
def order(number: str = "ORD-1", status: str = "SHIPPED", **extra: Any) -> dict:
    return {"order_id": f"id-{number}", "order_number": number, "status": status,
            "delivery_state": "IN_TRANSIT", "total_amount": "1499.00", "currency": "INR",
            "ordered_at": "2026-11-20T10:00:00+05:30"} | extra


def payment(number: str = "ORD-1", outcome: str = "SUCCESSFUL", **extra: Any) -> dict:
    return {"payment_id": f"p-{number}", "order_id": f"id-{number}", "order_number": number,
            "transaction_reference": f"PAY-{number}", "method": "CARD ****1111", "status": "COMPLETED",
            "outcome": outcome, "amount": "1499.00", "currency": "INR",
            "transaction_date": "2026-11-20T10:01:00+05:30"} | extra


def refund(number: str = "RFD-1", status: str = "PENDING_APPROVAL", **extra: Any) -> dict:
    return {"refund_id": f"id-{number}", "refund_number": number, "order_number": "ORD-1",
            "status": status, "amount": "1499.00", "currency": "INR", "reason_code": "DEFECTIVE_ITEM",
            "requested_at": "2026-11-25T10:00:00+05:30", "decided_at": None,
            "money_returned": False} | extra


def ticket(number: str = "TCK-1", status: str = "OPEN", priority: str = "MEDIUM", **extra: Any) -> dict:
    return {"ticket_id": f"id-{number}", "ticket_number": number, "subject": f"Subject {number}",
            "category": "ORDER", "priority": priority, "status": status,
            "created_at": "2026-12-01T10:00:00+05:30", "resolved_at": None} | extra


def staff_ticket(number: str = "TCK-1", **extra: Any) -> dict:
    return ticket(number, **{
        "customer_id": "c-1", "description": "The parcel is late", "assigned_agent_id": None,
        "resolution_notes": None, "updated_at": "2026-12-02T10:00:00+05:30",
    } | extra)


def customer() -> dict:
    return {"customer_id": "c-1", "full_name": "Test Customer", "email": "c***@example.com",
            "phone": None, "city": "Pune", "country": "India", "member_since": "2025-01-01",
            "account_active": True}


def conversation(identifier: str = "conv-1", title: str = "Late parcel", status: str = "ACTIVE") -> dict:
    return {"conversation_id": identifier, "title": title, "status": status,
            "created_at": "2026-12-01T10:00:00+05:30"}


def message(sender: str, content: str, identifier: str) -> dict:
    return {"message_id": identifier, "sender": sender, "content": content,
            "created_at": "2026-12-01T10:00:00+05:30"}


def chat_reply(text: str, status: str = "completed", **extra: Any) -> httpx.Response:
    return httpx.Response(200, json={
        "conversation_id": "conv-new", "message": text, "status": status,
        "requires_human_approval": status == "awaiting_approval", "ticket_id": None,
        "ticket_number": None, "sources": [], "next_steps": [],
    } | extra)


# ---------------------------------------------------------------------- driving
def signed_in(user: dict) -> Auth:
    return Auth("test-token", time.time() + 1800, user)


def _view_script(module: str) -> None:
    import importlib

    importlib.import_module(f"views.{module}").render()


def view(module: str, user: dict, **state: Any) -> AppTest:
    """Run one page as ``user``."""
    at = AppTest.from_function(_view_script, kwargs={"module": module}, default_timeout=TIMEOUT)
    at.session_state[AUTH] = signed_in(user)
    for name, value in state.items():
        at.session_state[name] = value
    return at.run()


def app(user: dict | None = None) -> AppTest:
    """Run the whole application."""
    at = AppTest.from_file(APP, default_timeout=TIMEOUT)
    if user:
        at.session_state[AUTH] = signed_in(user)
    return at.run()


def click(at: AppTest, label: str) -> AppTest:
    matches = [b for b in at.button if b.label == label]
    assert matches, f"no button {label!r} in {[b.label for b in at.button]}"
    return matches[0].click().run()


def text(at: AppTest) -> str:
    """Everything readable on the page, without Markdown escapes."""
    parts: list[str] = []
    for kind in ("title", "subheader", "markdown", "caption", "error", "warning", "info", "success", "code"):
        parts += [str(element.value) for element in at.get(kind)]
    return "\n".join(parts).replace("\\", "").replace("\u2060", "")


def metrics(at: AppTest) -> dict[str, str]:
    return {m.label: m.value for m in at.metric}


def no_exception(at: AppTest) -> None:
    assert not at.exception, [e.message for e in at.exception]
