"""Startup, configuration, health, middleware, security primitives. No database needed."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

from app.api.dependencies import Container
from app.core import security
from app.core.exceptions import AuthenticationError, ConfigurationError
from app.main import create_app
from app.middleware.rate_limit import RateLimiter
from app.services.health_service import check_readiness
from app.database.connection import create_db_engine
from tests.fixtures.api_fakes import SECRET, api_settings


def client(readiness=None, **settings) -> TestClient:
    config = api_settings(**settings)
    container = Container(config, readiness=readiness or (lambda: (True, {"database": "ok"})))
    return TestClient(create_app(container=container))


# --------------------------------------------------------------------- startup
@pytest.mark.parametrize("secret", ["", "too-short"])
def test_refuses_to_start_without_a_strong_secret(secret):
    with pytest.raises(ConfigurationError, match="SECRET_KEY"):
        create_app(api_settings(secret_key=secret))


def test_docs_are_on_in_development_and_off_in_production():
    assert client().get("/docs").status_code == 200
    production = client(app_env="production")
    assert production.get("/docs").status_code == 404
    assert production.get("/openapi.json").status_code == 404
    assert client(app_env="production", api_docs_enabled=True).get("/openapi.json").status_code == 200


def test_openapi_documents_security_errors_and_examples():
    spec = client().get("/openapi.json").json()
    assert spec["components"]["securitySchemes"]["OAuth2PasswordBearer"]["type"] == "oauth2"
    chat = spec["paths"]["/api/v1/chat"]["post"]
    assert {"401", "422", "429"} <= set(chat["responses"]) and chat["security"]
    assert spec["components"]["schemas"]["ChatRequest"]["examples"]
    assert {t["name"] for t in spec["tags"]} >= {"Chat", "Refunds", "Approvals"}


def test_every_business_endpoint_requires_authentication():
    app = client()
    spec = app.get("/openapi.json").json()
    checked = 0
    for path, operations in spec["paths"].items():
        if not path.startswith("/api/v1") or path.endswith("/auth/login"):
            continue
        url = path
        for name in ("conversation_id", "customer_id", "approval_id", "document_id"):
            url = url.replace(f"{{{name}}}", str(uuid.uuid4()))
        url = url.replace("{order_id}", "ORD-1").replace("{payment_id}", "PAY-1")
        url = url.replace("{refund_id}", "RFD-1").replace("{ticket_id}", "TCK-1")
        for method in operations:
            response = app.request(method.upper(), url, json={})
            assert response.status_code == 401, f"{method} {path}: {response.status_code}"
            assert response.json()["error"]["code"] == "UNAUTHENTICATED"
            assert response.headers["WWW-Authenticate"] == "Bearer"
            checked += 1
    assert checked == 35


# ---------------------------------------------------------------------- health
def test_health_endpoints():
    up = client()
    assert up.get("/health/live").json() == {"status": "alive"}
    assert up.get("/health/ready").json()["status"] == "ready"
    assert up.get("/health").json()["status"] == "ok"
    down = client(readiness=lambda: (False, {"database": "failed"}))
    assert down.get("/health/ready").status_code == 503
    assert down.get("/health").status_code == 200 and down.get("/health").json()["status"] == "degraded"
    assert down.get("/health/live").status_code == 200


def test_readiness_never_reveals_connection_details():
    engine = create_db_engine("postgresql+psycopg://someone:hunter2@127.0.0.1:1/nowhere")
    ready, checks = check_readiness(engine)
    engine.dispose()
    assert not ready and checks["database"] == "failed"
    assert set(checks.values()) <= {"failed", "configured", "not_configured"}


# ------------------------------------------------------------------ middleware
def test_request_id_and_security_headers():
    app = client()
    supplied = app.get("/health/live", headers={"X-Request-ID": "trace-12345678"})
    assert supplied.headers["X-Request-ID"] == "trace-12345678"
    unsafe = app.get("/health/live", headers={"X-Request-ID": "bad id <script>"})
    assert unsafe.headers["X-Request-ID"] != "bad id <script>" and len(unsafe.headers["X-Request-ID"]) == 32
    assert supplied.headers["X-Content-Type-Options"] == "nosniff"
    assert supplied.headers["Cache-Control"] == "no-store"


def test_cors_allows_only_configured_origins():
    app = client(cors_origins="http://localhost:8501")
    headers = {"Access-Control-Request-Method": "POST"}
    allowed = app.options("/api/v1/chat", headers=headers | {"Origin": "http://localhost:8501"})
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:8501"
    other = app.options("/api/v1/chat", headers=headers | {"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in other.headers


def test_oversized_requests_are_rejected():
    app = client(max_request_bytes=2048)
    big = app.post("/api/v1/chat", content=b"x" * 5000)
    assert big.status_code == 413 and big.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
    chunked = app.post("/api/v1/chat", content=iter([b"x" * 1500, b"x" * 1500]))  # no Content-Length
    assert chunked.status_code == 413


def test_validation_errors_name_the_field_but_not_the_value():
    response = client().post("/api/v1/auth/login", data={"password": "hunter2-secret"})
    assert response.status_code == 422
    body = response.json()
    assert body["success"] is False and body["error"]["code"] == "VALIDATION_ERROR"
    assert body["error"]["details"][0]["field"] == "body.username"
    assert "hunter2" not in response.text


@pytest.mark.parametrize(
    ("raised", "status", "code"),
    [
        (RuntimeError("password=hunter2"), 500, "INTERNAL_ERROR"),
        (OperationalError("SELECT secret", {}, Exception("password=hunter2")), 503, "SERVICE_UNAVAILABLE"),
        (ConfigurationError("DATABASE_URL is not set"), 503, "SERVICE_UNAVAILABLE"),
    ],
)
def test_errors_never_leak_internals(raised, status, code):
    def broken():
        raise raised

    response = client(readiness=broken).get("/health")
    assert response.status_code == status and response.json()["error"]["code"] == code
    assert "hunter2" not in response.text and "SELECT" not in response.text
    assert "DATABASE_URL" not in response.text and response.headers["X-Request-ID"]


def test_unknown_route_and_method_use_the_error_format():
    app = client()
    assert app.get("/nope").json()["error"]["code"] == "RESOURCE_NOT_FOUND"
    assert app.delete("/health/live").json()["error"]["code"] == "METHOD_NOT_ALLOWED"


# -------------------------------------------------------- security primitives
def test_passwords_are_hashed_with_argon2():
    stored = security.hash_password("a-long-password")
    assert stored.startswith("$argon2id$") and "a-long-password" not in stored
    assert security.verify_password(stored, "a-long-password")
    assert not security.verify_password(stored, "another")
    for unusable in (None, "", "!seed-account-no-login", "$argon2-garbage"):
        assert not security.verify_password(unusable, "anything")


def test_tokens_expire_and_cannot_be_forged():
    settings = api_settings(access_token_expire_minutes=5)
    user = uuid.uuid4()
    assert security.decode_access_token(security.create_access_token(user, settings), settings) == user
    old = security.create_access_token(user, settings, now=datetime.now(UTC) - timedelta(minutes=6))
    with pytest.raises(AuthenticationError, match="expired"):
        security.decode_access_token(old, settings)

    claims = {"sub": str(user), "iss": settings.jwt_issuer, "typ": "access",
              "iat": datetime.now(UTC), "exp": datetime.now(UTC) + timedelta(minutes=5)}
    forged = [
        jwt.encode(claims, "another-key-of-sufficient-length-000000000", algorithm="HS256"),
        jwt.encode(claims, None, algorithm="none"),
        jwt.encode(claims | {"typ": "refresh"}, SECRET, algorithm="HS256"),
        jwt.encode(claims | {"iss": "someone-else"}, SECRET, algorithm="HS256"),
        jwt.encode(claims | {"sub": "not-a-uuid"}, SECRET, algorithm="HS256"),
        jwt.encode({k: v for k, v in claims.items() if k != "exp"}, SECRET, algorithm="HS256"),
        "garbage",
    ]
    for token in forged:
        with pytest.raises(AuthenticationError):
            security.decode_access_token(token, settings)


def test_unsafe_settings_are_rejected():
    with pytest.raises(ValidationError):
        api_settings(app_env="production", cors_origins="*")
    with pytest.raises(ValidationError):
        api_settings(upload_allowed_types="pdf,exe")
    with pytest.raises(ValidationError):
        api_settings(jwt_algorithm="none")


def test_rate_limiter_window():
    now = [0.0]
    limiter = RateLimiter(window_seconds=60, clock=lambda: now[0])
    assert [limiter.hit("a", 2) for _ in range(3)] == [0, 0, 60]
    assert limiter.hit("b", 2) == 0  # keys are independent
    now[0] = 59
    assert limiter.hit("a", 2) == 1
    now[0] = 61
    assert limiter.hit("a", 2) == 0


def test_request_log_has_the_route_but_no_identifiers_or_query(caplog):
    app = client()
    with caplog.at_level("INFO", logger="app.api.request"):
        app.get("/api/v1/orders/ORD-2026-9999?email=someone@example.com")
    line = caplog.records[-1].getMessage()
    assert "/api/v1/orders/{order_id} 401" in line
    assert "ORD-2026" not in line and "someone" not in line
