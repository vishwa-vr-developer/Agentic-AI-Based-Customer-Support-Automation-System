"""Sign-in, tokens, roles and rate limiting against real stored users."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.core.security import create_access_token
from app.database.session import session_scope
from app.models import AuditLog, UserRole
from app.services import auth_service
from tests.fixtures.api_fakes import PASSWORD, Api


def login(api: Api, email: str, password: str = PASSWORD):
    return api.client.post("/api/v1/auth/login", data={"username": email, "password": password})


def test_login_returns_a_working_token(api: Api):
    email = api.with_password(api.shop.customer.user_id)
    response = login(api, email.upper())
    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer" and body["expires_in"] == 1800
    me = api.data(api.get("/auth/me", {"Authorization": f"Bearer {body['access_token']}"}))
    assert me["role"] == "CUSTOMER" and me["customer_id"] == str(api.shop.customer.id)
    assert "password" not in str(me)


def test_all_login_failures_look_the_same(api: Api):
    email = api.with_password(api.shop.customer.user_id)
    unusable = api.set_user(api.shop.other.user_id)  # test/seed marker hash
    inactive = api.with_password(api.shop.agent.id)
    api.set_user(api.shop.agent.id, is_active=False)
    failures = [
        login(api, email, "wrong-password"), login(api, "nobody@example.com"),
        login(api, unusable), login(api, inactive), login(api, email, "x" * 500),
    ]
    assert {r.status_code for r in failures} == {401}
    assert len({r.json()["message"] for r in failures}) == 1
    denied = api.shop.query(AuditLog, action="auth.login", outcome="DENIED")
    assert len(denied) == 4  # the oversized password never reaches the hash


def test_expired_and_invalid_tokens_are_refused(api: Api):
    old = create_access_token(
        api.shop.customer.user_id, api.container.settings, now=datetime.now(UTC) - timedelta(hours=1)
    )
    expired = api.get("/auth/me", {"Authorization": f"Bearer {old}"})
    assert expired.status_code == 401 and "expired" in expired.json()["message"]
    assert api.get("/auth/me", {"Authorization": "Bearer nonsense"}).status_code == 401
    assert api.get("/auth/me", api.token(uuid.uuid4())).status_code == 401


def test_the_database_decides_role_and_active_state_on_every_request(api: Api):
    token = api.agent
    assert api.get("/approvals/pending", token).status_code == 200
    api.set_user(api.shop.agent.id, role=UserRole.CUSTOMER)
    assert api.get("/approvals/pending", token).status_code == 403
    api.set_user(api.shop.agent.id, role=UserRole.SUPPORT_AGENT, is_active=False)
    assert api.get("/approvals/pending", token).status_code == 401


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/approvals/pending"),
        ("GET", f"/approvals/{uuid.uuid4()}"),
        ("POST", f"/approvals/{uuid.uuid4()}/approve"),
        ("POST", "/refunds/RFD-1/approve"),
        ("POST", "/refunds/RFD-1/reject"),
        ("PATCH", "/tickets/TCK-1"),
        ("GET", f"/customers/{uuid.uuid4()}"),
        ("GET", "/knowledge-base/documents"),
        ("DELETE", f"/knowledge-base/documents/{uuid.uuid4()}"),
        ("POST", "/knowledge-base/search"),
    ],
)
def test_customers_cannot_use_staff_endpoints(api: Api, method, path):
    body = {"reason": "please", "query": "refund", "status": "CLOSED"}
    if path.endswith("search"):
        body = {"query": "refund"}
    elif path.startswith("/tickets"):
        body = {"status": "CLOSED"}
    elif path.endswith(("approve", "reject")):
        body = {"reason": "please"}
    response = api.client.request(method, f"/api/v1{path}", headers=api.me, json=body)
    assert response.status_code == 403, response.text
    assert response.json()["error"]["code"] == "FORBIDDEN"


def test_staff_cannot_act_as_a_customer(api: Api):
    for who in (api.agent, api.admin):
        assert api.chat("hello", who=who).status_code == 403
        assert api.get("/customers/me", who).status_code == 403
        assert api.refund("ORD-1", who=who).status_code == 403
        assert api.post("/conversations", who, json={}).status_code == 403


def test_support_agents_are_not_administrators(api: Api):
    files = {"file": ("a.txt", b"some text", "text/plain")}
    assert api.post("/knowledge-base/documents", api.agent, files=files).status_code == 403
    gone = api.client.delete(f"/api/v1/knowledge-base/documents/{uuid.uuid4()}", headers=api.agent)
    assert gone.status_code == 403
    assert api.get("/knowledge-base/documents", api.agent).status_code == 200


def test_password_change(api: Api):
    email = api.with_password(api.shop.customer.user_id)

    def change(current: str, new: str):
        return api.post("/auth/password", json={"current_password": current, "new_password": new})

    assert change("wrong", "a-brand-new-password").status_code == 401
    assert change(PASSWORD, "short").status_code == 422
    assert change(PASSWORD, "a-brand-new-password").status_code == 200
    assert login(api, email).status_code == 401
    assert login(api, email, "a-brand-new-password").status_code == 200


def test_account_provisioning(api: Api):
    with session_scope(api.shop.factory) as session:
        auth_service.create_user(
            session, email="New.Person@Example.com", full_name="New Person",
            role=UserRole.CUSTOMER, password=PASSWORD,
        )
    token = login(api, "new.person@example.com").json()["access_token"]
    me = api.data(api.get("/auth/me", {"Authorization": f"Bearer {token}"}))
    assert me["customer_id"] is not None


def test_login_is_rate_limited(api_factory):
    api = api_factory(rate_limit_enabled=True, rate_limit_login_per_minute=3)
    codes = [login(api, "nobody@example.com", "x").status_code for _ in range(4)]
    assert codes == [401, 401, 401, 429]
    blocked = login(api, "other@example.com", "x")  # same client address
    assert blocked.status_code == 429 and int(blocked.headers["Retry-After"]) >= 1


def test_chat_and_writes_are_rate_limited_per_user(api_factory):
    api = api_factory(rate_limit_enabled=True, rate_limit_chat_per_minute=1, rate_limit_write_per_minute=1)
    assert api.chat("hello").status_code == 200
    assert api.chat("hello again").status_code == 429
    assert api.chat("hello", who=api.stranger).status_code == 200
    assert api.post("/conversations", json={}).status_code == 201
    assert api.post("/conversations", json={}).json()["error"]["code"] == "RATE_LIMITED"
