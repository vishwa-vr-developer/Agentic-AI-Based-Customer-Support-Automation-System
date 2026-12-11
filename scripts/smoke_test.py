"""Check a running deployment from outside. Standard library only.

    python scripts/smoke_test.py                              # API on 127.0.0.1:8000
    python scripts/smoke_test.py --url https://support.example.com --via-proxy
    python scripts/smoke_test.py --url https://localhost --via-proxy --insecure   # self-signed

Without accounts only health and access control are checked. Set these to check the rest
(never on the command line):
    SMOKE_CUSTOMER_EMAIL, SMOKE_CUSTOMER_PASSWORD, SMOKE_ADMIN_EMAIL, SMOKE_ADMIN_PASSWORD

``--write`` also creates records (a conversation, one chat turn, a refund request that an
administrator then rejects). Use it on test installations with the seed data only.
"""

from __future__ import annotations

import argparse
import json
import os
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid


class Skip(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Client:
    def __init__(self, base: str, insecure: bool, timeout: float) -> None:
        self.base, self.timeout = base.rstrip("/"), timeout
        context = ssl.create_default_context()
        if insecure:
            context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
        self.opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=context), _NoRedirect)

    def call(self, method: str, path: str, *, token: str | None = None, body=None, form=None, headers=None):
        headers = dict(headers or {})
        data = None
        if body is not None:
            data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
        if form is not None:
            data = urllib.parse.urlencode(form).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                status, raw, found = response.status, response.read(), response.headers
        except urllib.error.HTTPError as exc:
            status, raw, found = exc.code, exc.read(), exc.headers
        try:
            return status, json.loads(raw), found
        except ValueError:
            return status, raw.decode("utf-8", "replace"), found


def expect(condition: bool, detail: str) -> None:
    if not condition:
        raise AssertionError(detail)


def account(prefix: str) -> tuple[str, str]:
    email, password = os.environ.get(f"{prefix}_EMAIL"), os.environ.get(f"{prefix}_PASSWORD")
    if not (email and password):
        raise Skip(f"{prefix}_EMAIL / _PASSWORD not set")
    return email, password


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--frontend-url", help="default: port 8501 locally, the same URL via the proxy")
    parser.add_argument("--via-proxy", action="store_true", help="the URL is the HTTPS proxy")
    parser.add_argument("--insecure", action="store_true", help="accept a self-signed certificate")
    parser.add_argument("--write", action="store_true", help="also create test records")
    parser.add_argument("--timeout", type=float, default=150)
    args = parser.parse_args()

    api = Client(args.url, args.insecure, args.timeout)
    ui = Client(args.frontend_url or (args.url if args.via_proxy else "http://127.0.0.1:8501"),
                args.insecure, args.timeout)
    tokens: dict[str, str] = {}
    state: dict[str, str] = {}
    results: list[tuple[str, str, str]] = []

    def check(name):
        def run(function):
            try:
                function()
                results.append(("PASS", name, ""))
            except Skip as exc:
                results.append(("SKIP", name, str(exc)))
            except Exception as exc:  # one failed check must not hide the others
                results.append(("FAIL", name, f"{type(exc).__name__}: {exc}"))
            print(*results[-1])
            return function
        return run

    def token(role: str) -> str:
        if role not in tokens:
            raise Skip(f"not signed in as {role}")
        return tokens[role]

    def get(path: str, role: str, status: int = 200):
        found, body, _ = api.call("GET", "/api/v1" + path, token=token(role))
        expect(found == status, f"GET {path}: {found}, expected {status}")
        return body["data"] if status == 200 else body

    @check("API is alive")
    def _():
        status, body, headers = api.call("GET", "/health/live")
        expect(status == 200 and body == {"status": "alive"}, f"{status}")
        expect(headers.get("X-Content-Type-Options") == "nosniff", "security header missing")
        if args.via_proxy:
            expect("max-age" in (headers.get("Strict-Transport-Security") or ""), "HSTS missing")

    @check("readiness: database, vector store, schema")
    def _():
        status, body, _headers = api.call("GET", "/health/ready")
        if args.via_proxy:
            expect(status == 404, f"readiness details are public ({status})")
        else:
            expect(status == 200 and body["status"] == "ready", f"{status} {body}")

    @check("frontend is healthy")
    def _():
        status, body, _headers = ui.call("GET", "/_stcore/health")
        expect(status == 200 and str(body).strip() == "ok", f"{status}")

    @check("requests without a token are refused")
    def _():
        for path in ("/api/v1/auth/me", "/api/v1/approvals/pending"):
            status, _body, _headers = api.call("GET", path)
            expect(status == 401, f"{path}: {status}")

    @check("API documentation is not published")
    def _():
        status, body, _headers = api.call("GET", "/openapi.json")
        expect(status != 200 or "openapi" not in str(body)[:200], "openapi.json is public")

    for role, prefix in (("CUSTOMER", "SMOKE_CUSTOMER"), ("ADMIN", "SMOKE_ADMIN")):
        @check(f"{role.lower()} can sign in")
        def _(role=role, prefix=prefix):
            email, password = account(prefix)
            status, body, _headers = api.call("POST", "/api/v1/auth/login",
                                              form={"username": email, "password": password})
            expect(status == 200, f"{status}")
            tokens[role] = body["access_token"]
            expect(get("/auth/me", role)["role"] == role, "unexpected role")

    @check("customer sees own records but no staff pages")
    def _():
        get("/customers/me", "CUSTOMER")
        state["orders"] = str(get("/customers/me/orders", "CUSTOMER")["total"])
        get("/customers/me/payments", "CUSTOMER")
        get("/customers/me/tickets", "CUSTOMER")
        get("/approvals/pending", "CUSTOMER", 403)
        get("/knowledge-base/documents", "CUSTOMER", 403)

    @check("administrator sees queues and the knowledge base")
    def _():
        for path in ("/approvals/pending", "/tickets", "/refunds", "/knowledge-base/documents"):
            get(path, "ADMIN")

    def writing() -> None:
        if not args.write:
            raise Skip("needs --write")

    @check("chat answers and the history is stored")
    def _():
        writing()
        status, body, _headers = api.call(
            "POST", "/api/v1/chat", token=token("CUSTOMER"), body={"message": "Where is my latest order?"})
        expect(status == 200, f"{status} {body}")
        state["chat"] = body["status"]
        history = get(f"/conversations/{body['conversation_id']}/messages", "CUSTOMER")
        expect(history["total"] >= 2, "messages were not stored")
        print("     chat status:", body["status"], "(escalated is expected without a Gemini key)")

    @check("ticket is created and visible to staff")
    def _():
        writing()
        status, body, _headers = api.call(
            "POST", "/api/v1/tickets", token=token("CUSTOMER"),
            body={"subject": "Smoke test", "description": "Created by scripts/smoke_test.py", "category": "OTHER"})
        expect(status == 201, f"{status} {body}")
        get(f"/tickets/{body['data']['ticket_id']}", "ADMIN")

    @check("refund request waits for a person, who decides it")
    def _():
        writing()
        token("ADMIN")
        status, body, _headers = api.call(
            "POST", "/api/v1/refunds", token=token("CUSTOMER"),
            headers={"Idempotency-Key": str(uuid.uuid4())},
            body={"order_number": os.environ.get("SMOKE_REFUND_ORDER", "ORD-2026-1009"),
                  "reason_code": "DEFECTIVE_ITEM", "reason_text": "Smoke test"})
        if status == 409:
            raise Skip("the order is not eligible (perhaps already requested)")
        expect(status == 201, f"{status} {body}")
        refund = body["data"]["refund"]
        expect(refund["status"] not in ("COMPLETED", "PROCESSED"), "money must not move by itself")
        status, body, _headers = api.call(
            "POST", f"/api/v1/refunds/{refund['refund_id']}/reject", token=token("ADMIN"),
            body={"reason": "Smoke test"})
        expect(status == 200 and body["data"]["refund"]["status"] == "REJECTED", f"{status} {body}")

    counts = {kind: sum(1 for result in results if result[0] == kind) for kind in ("PASS", "FAIL", "SKIP")}
    print(f"\n{counts['PASS']} passed, {counts['FAIL']} failed, {counts['SKIP']} skipped")
    return 1 if counts["FAIL"] else 0


if __name__ == "__main__":
    sys.exit(main())
