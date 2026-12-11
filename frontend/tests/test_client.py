"""API client, settings and text helpers."""

from __future__ import annotations

import re

import httpx
import pytest

from api.client import ApiError
from api.endpoints import SupportApi
from config import Settings, load_settings
from fake_backend import body, chat_reply, fail, ok, page
from utils import data
from utils.format import escape, money

SETTINGS = Settings(api_url="http://backend.test")


def api(**kwargs) -> SupportApi:
    return SupportApi(SETTINGS, **kwargs)


def test_envelope_is_unwrapped_and_token_is_sent(backend):
    backend.on("GET", "/auth/me", ok({"role": "CUSTOMER"}, "Done"))
    reply = api(token="secret-token").me()
    assert (reply.data, reply.message, reply.status) == ({"role": "CUSTOMER"}, "Done", 200)
    assert backend.requests[0].headers["Authorization"] == "Bearer secret-token"
    assert "secret-token" not in repr(api(token="secret-token"))


def test_unwrapped_chat_reply_and_empty_parameters(backend):
    backend.on("POST", "/chat", chat_reply("Hello"))
    backend.on("GET", "/refunds", page([]))
    assert api().chat("Hi", "conv-1").data["message"] == "Hello"
    api().refunds(status=None, page_size=5)
    assert dict(backend.requests[-1].url.params) == {"page_size": "5"}


def test_identifiers_cannot_change_the_path(backend):
    api_client = api()
    with pytest.raises(ApiError):
        api_client.order("../auth/me")
    assert backend.requests[-1].url.raw_path == b"/api/v1/orders/..%2Fauth%2Fme"


@pytest.mark.parametrize(("response", "status", "expected"), [
    (fail(404, "RESOURCE_NOT_FOUND", "Order not found"), 404, "Order not found"),
    (fail(422, "VALIDATION_ERROR", "The request is not valid",
          [{"field": "body.subject", "message": "Field required"}]), 422, "subject: Field required"),
    (fail(429, "RATE_LIMITED", "Too many requests", headers={"Retry-After": "7"}), 429, "7 seconds"),
    (fail(500, "INTERNAL_ERROR", "Something went wrong", headers={"X-Request-ID": "req-123"}), 500,
     "Reference: req-123"),
    (httpx.Response(502, text="<html>proxy error</html>"), 502, "unexpected answer"),
])
def test_errors_have_readable_messages(backend, response, status, expected):
    backend.on("GET", "/orders/.*", response)
    with pytest.raises(ApiError) as caught:
        api().order("ORD-1")
    assert caught.value.status == status and expected in caught.value.message
    assert "<html>" not in caught.value.message


@pytest.mark.parametrize(("failure", "code"), [
    (httpx.ConnectError("refused 10.0.0.5"), "UNAVAILABLE"),
    (httpx.ReadTimeout("slow"), "TIMEOUT"),
])
def test_network_failures_hide_details(backend, failure, code):
    def broken(_):
        raise failure

    backend.on("GET", "/auth/me", broken)
    with pytest.raises(ApiError) as caught:
        api().me()
    assert caught.value.code == code and caught.value.outcome_unknown
    assert "10.0.0.5" not in caught.value.message


def test_expiry_callback_only_for_a_signed_in_request(backend):
    expired = []
    backend.on("GET", "/auth/me", fail(401, "UNAUTHENTICATED", "Invalid token"))
    backend.on("POST", "/auth/login", fail(401, "UNAUTHENTICATED", "Wrong"))
    backend.on("POST", "/auth/password", fail(401, "UNAUTHENTICATED", "The current password is incorrect"))
    client = api(token="t", on_unauthorized=lambda: expired.append(True))
    for call in (lambda: api(on_unauthorized=lambda: expired.append(True)).login("a@b.c", "x"),
                 lambda: client.change_password("old", "new")):
        with pytest.raises(ApiError):
            call()
    assert expired == []
    with pytest.raises(ApiError):
        client.me()
    assert expired == [True]


def test_writes_are_reported_even_when_they_fail(backend):
    writes = []
    backend.on("GET", "/tickets", page([]))
    backend.on("POST", "/tickets", fail(503, "SERVICE_UNAVAILABLE", "Down"))
    client = api(on_write=lambda: writes.append(True))
    client.tickets()
    assert writes == []
    with pytest.raises(ApiError):
        client.create_ticket({})
    assert writes == [True]


def test_upload_is_multipart_and_login_is_a_form(backend):
    backend.on("POST", "/knowledge-base/documents", ok({"duplicate": False}, status=201))
    backend.on("POST", "/auth/login", httpx.Response(200, json={"access_token": "a", "expires_in": 60}))
    api().upload_document("policy.txt", b"text", "text/plain", {"visibility": "PUBLIC"})
    upload = backend.requests[-1]
    assert upload.headers["content-type"].startswith("multipart/form-data")
    assert b'filename="policy.txt"' in upload.content and b"PUBLIC" in upload.content
    api().login("a@b.c", "p&ss word")
    assert backend.requests[-1].content == b"username=a%40b.c&password=p%26ss+word"


def test_fetch_all_follows_pages_up_to_the_limit(backend):
    def numbers(request):
        number = int(request.url.params["page"])
        return page([{"n": i} for i in range((number - 1) * 100, min(number * 100, 250))], total=250)

    backend.on("GET", "/tickets", numbers)
    items, total = data.fetch_all(api().tickets)
    assert (len(items), total) == (250, 250)
    items, total = data.fetch_all(api().tickets, limit=120)
    assert (len(items), total) == (120, 250)


def test_only_frontend_settings_are_read_from_the_env_file(tmp_path):
    file = tmp_path / ".env"
    file.write_text(
        "BACKEND_API_URL=http://api.internal:9000/\nUPLOAD_ALLOWED_TYPES=PDF, .txt\n"
        "RAG_MAX_FILE_MB=3\nSECRET_KEY=backend-only\nDATABASE_URL=postgresql://x\n", encoding="utf-8"
    )
    settings = load_settings({}, file)
    assert settings.api_url == "http://api.internal:9000"
    assert settings.upload_types == ("pdf", "txt") and settings.max_upload_mb == 3
    assert "backend-only" not in repr(settings) and "postgresql" not in repr(settings)
    assert load_settings({"BACKEND_API_URL": "https://other"}, file).api_url == "https://other"
    assert load_settings({"BACKEND_API_URL": "file:///etc", "API_TIMEOUT_SECONDS": "no"}, None) == Settings()


def test_pasted_addresses_do_not_become_links():
    escaped = escape("see http://evil.example, HTTPS://x.y and www.evil.example")
    assert not re.search(r"(?i)(https?|ftp)\\?:|www\\?\.", escaped)


def test_user_text_cannot_become_markup():
    escaped = escape("![x](http://evil) <b>$1</b> :red[hi]")
    for raw in ("![", "](", "<b>", ":red["):
        assert raw not in escaped
    assert money("1499", "INR") == "INR 1,499.00" and money(None, "INR") == "Not available"
    assert body(httpx.Request("POST", "http://x", json={"a": 1})) == {"a": 1}
