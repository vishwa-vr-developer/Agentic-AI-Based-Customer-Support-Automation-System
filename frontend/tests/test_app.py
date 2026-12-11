"""Start-up, sign-in, sign-out, session expiry and role-based navigation."""

from __future__ import annotations

import time
from types import SimpleNamespace

import httpx
import pytest

import navigation
from auth import session
from auth.session import AUTH, Auth
from fake_backend import (
    ADMIN_USER,
    AGENT_USER,
    CUSTOMER_USER,
    app,
    click,
    customer,
    fail,
    no_exception,
    ok,
    page,
    text,
    view,
)


def _customer_records(backend):
    for path in ("/customers/me/orders", "/customers/me/tickets", "/refunds", "/conversations"):
        backend.on("GET", path, page([]))
    backend.on("GET", "/customers/me", ok(customer()))


def _accounts(backend, user=CUSTOMER_USER, password="correct-password"):
    def login(request):
        if f"password={password}".encode() not in request.content:
            return fail(401, "UNAUTHENTICATED", "Incorrect email or password")
        return httpx.Response(200, json={"access_token": "tok-123", "token_type": "bearer",
                                         "expires_in": 1800})

    backend.on("POST", "/auth/login", login)
    backend.on("GET", "/auth/me", ok(user))


def _sign_in(at, password="correct-password", email="customer@example.com"):
    at.text_input(key="login_email").input(email)
    at.text_input(key="login_password").input(password)
    return click(at, "Sign in")


def test_the_app_starts_on_the_login_page(backend):
    at = app()
    no_exception(at)
    assert [t.value for t in at.title] == ["Customer Support"]
    assert backend.requests == []
    assert "Register" not in [b.label for b in at.button]  # the backend has no registration


def test_signing_in_shows_the_dashboard_and_never_the_token(backend):
    _accounts(backend)
    _customer_records(backend)
    at = _sign_in(app())
    no_exception(at)
    assert at.session_state[AUTH].user["role"] == "CUSTOMER"
    assert "Welcome, Test" in text(at)
    assert "tok-123" not in text(at) and "tok-123" not in repr(at.session_state[AUTH])
    assert "login_password" not in at.session_state
    assert len(backend.sent("POST", "/auth/login")) == 1


@pytest.mark.parametrize(("email", "password", "expected"), [
    ("", "x", "Enter your email address."),
    ("customer@example.com", "", "Enter your password."),
    ("customer@example.com", "wrong-password", "Incorrect email or password."),
])
def test_login_problems_are_explained(backend, email, password, expected):
    _accounts(backend)
    at = _sign_in(app(), password, email)
    no_exception(at)
    assert expected in text(at) and AUTH not in at.session_state


def test_login_when_the_backend_is_down(backend):
    def down(_):
        raise httpx.ConnectError("refused")

    backend.on("POST", "/auth/login", down)
    at = _sign_in(app())
    assert "cannot be reached" in text(at) and AUTH not in at.session_state


def test_sign_out_clears_the_session(backend):
    _customer_records(backend)
    at = app(CUSTOMER_USER)
    at.session_state["chat_conversation"] = "conv-1"
    at.run()
    click(at, "Sign out")
    assert AUTH not in at.session_state and "chat_conversation" not in at.session_state
    assert [t.value for t in at.title] == ["Customer Support"]


def test_an_expired_token_returns_to_login_without_a_request(backend):
    at = app()
    at.session_state[AUTH] = Auth("old", time.time() - 1, CUSTOMER_USER)
    at.run()
    assert "session has expired" in text(at) and AUTH not in at.session_state
    assert backend.requests == []


def test_a_rejected_token_returns_to_login(backend):
    _customer_records(backend)
    backend.on("GET", "/customers/me/orders", fail(401, "UNAUTHENTICATED", "Invalid token"))
    at = app(CUSTOMER_USER)
    no_exception(at)
    assert "session has expired" in text(at) and AUTH not in at.session_state


def test_each_role_gets_its_own_pages():
    assert [e.key for e in navigation.PAGES["CUSTOMER"]] == [
        "dashboard", "chat", "orders", "payments", "refunds", "tickets", "settings"]
    agent = [e.key for e in navigation.PAGES["SUPPORT_AGENT"]]
    assert agent == ["support-dashboard", "ticket-management", "approvals", "knowledge-base", "settings"]
    assert [e.key for e in navigation.PAGES["ADMIN"]] == ["admin", *agent]
    assert navigation.build("SOMETHING_ELSE") == {}


@pytest.mark.parametrize(("module", "user"), [
    ("admin_dashboard", AGENT_USER), ("admin_dashboard", CUSTOMER_USER),
    ("approvals", CUSTOMER_USER), ("ticket_management", CUSTOMER_USER),
    ("knowledge_base", CUSTOMER_USER), ("agent_dashboard", CUSTOMER_USER),
    ("chat", AGENT_USER), ("refunds", ADMIN_USER), ("customer_dashboard", ADMIN_USER),
])
def test_pages_refuse_the_wrong_role_without_calling_the_api(backend, module, user):
    at = view(module, user)
    assert "You do not have access to this page." in text(at)
    assert backend.requests == []


def test_changing_the_password(backend):
    backend.on("GET", "/health", httpx.Response(200, json={"status": "ok", "checks": {}}))
    backend.on("POST", "/auth/password", fail(401, "UNAUTHENTICATED", "The current password is incorrect"))
    at = view("settings", CUSTOMER_USER)

    def fill(new, repeat):
        keys = [i.key for i in at.text_input]
        at.text_input(key=keys[0]).input("my-old-password")
        at.text_input(key=keys[1]).input(new)
        at.text_input(key=keys[2]).input(repeat)
        click(at, "Change password")

    fill("short", "short")
    assert "at least 10 characters" in text(at)
    fill("a-new-password", "a-different-one")
    assert "do not match" in text(at) and not backend.sent("POST", "/auth/password")
    fill("a-new-password", "a-new-password")
    assert "current password is incorrect" in text(at)
    assert AUTH in at.session_state  # a wrong password does not end the session
    backend.on("POST", "/auth/password", ok(None, "Password changed"))
    fill("a-new-password", "a-new-password")
    assert "Your password was changed." in text(at)
    assert [i.value for i in at.text_input] == ["", "", ""]  # passwords are not kept


@pytest.mark.parametrize(("header", "connection", "expected"), [
    ("203.0.113.7", "172.18.0.5", "203.0.113.7"),  # behind the reverse proxy
    ("198.51.100.1, 203.0.113.7", None, "203.0.113.7"),  # only the nearest proxy's entry
    (None, "192.0.2.4", "192.0.2.4"),
    ("not-an-address", None, None),
    (None, None, None),
])
def test_browser_address(monkeypatch, header, connection, expected):
    headers = {"X-Forwarded-For": header} if header else {}
    monkeypatch.setattr(session.st, "context", SimpleNamespace(headers=headers, ip_address=connection))
    assert session.browser_address() == expected


def test_sign_in_sends_the_browser_address(backend, monkeypatch):
    _accounts(backend)
    monkeypatch.setattr(session, "browser_address", lambda: "203.0.113.7")
    session.login("customer@example.com", "correct-password")
    sent = backend.requests[0].headers
    assert sent["X-Forwarded-For"] == "203.0.113.7"
