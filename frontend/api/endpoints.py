"""One method per backend endpoint the UI uses (see docs/API.md).

List methods accept ``page``, ``page_size`` and ``order``.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from api.client import ApiClient, Reply
from config import Settings

V1 = "/api/v1"


def _id(value: Any) -> str:
    return quote(str(value), safe="")


class SupportApi(ApiClient):
    def __init__(self, settings: Settings, **kwargs: Any) -> None:
        super().__init__(settings.api_url, timeout=settings.timeout, **kwargs)
        self.settings = settings

    def _get(self, path: str, **params: Any) -> Reply:
        return self.request("GET", V1 + path, params=params)

    def _post(self, path: str, **kwargs: Any) -> Reply:
        return self.request("POST", V1 + path, **kwargs)

    # ------------------------------------------------------------ account, health
    def login(self, email: str, password: str, client_ip: str | None = None) -> Reply:
        # The API limits sign-ins per address. Without this, every browser would count as
        # this server and share one limit. The API believes it only from a trusted peer.
        return self._post("/auth/login", form={"username": email, "password": password},
                          headers={"X-Forwarded-For": client_ip} if client_ip else None,
                          expire_on_401=False)

    def me(self) -> Reply:
        return self._get("/auth/me")

    def change_password(self, current: str, new: str) -> Reply:
        # 401 here means the current password is wrong, not that the session ended.
        return self._post("/auth/password", json={"current_password": current, "new_password": new},
                          expire_on_401=False)

    def health(self) -> Reply:
        return self.request("GET", "/health")

    # -------------------------------------------------------- chat, conversations
    def chat(self, message: str, conversation_id: str) -> Reply:
        return self._post("/chat", json={"message": message, "conversation_id": conversation_id},
                          timeout=self.settings.chat_timeout)

    def create_conversation(self, title: str | None) -> Reply:
        return self._post("/conversations", json={"title": title})

    def conversations(self, **page: Any) -> Reply:
        return self._get("/conversations", **page)

    def conversation(self, conversation_id: str) -> Reply:
        return self._get(f"/conversations/{_id(conversation_id)}")

    def messages(self, conversation_id: str, **page: Any) -> Reply:
        return self._get(f"/conversations/{_id(conversation_id)}/messages", **page)

    # --------------------------------------------------- customers, orders, money
    def my_profile(self) -> Reply:
        return self._get("/customers/me")

    def my_orders(self, **page: Any) -> Reply:
        return self._get("/customers/me/orders", **page)

    def my_payments(self, **page: Any) -> Reply:
        return self._get("/customers/me/payments", **page)

    def my_tickets(self, **page: Any) -> Reply:
        return self._get("/customers/me/tickets", **page)

    def customer(self, customer_id: str) -> Reply:
        return self._get(f"/customers/{_id(customer_id)}")

    def order(self, reference: str) -> Reply:
        return self._get(f"/orders/{_id(reference)}")

    def refunds(self, **filters: Any) -> Reply:
        return self._get("/refunds", **filters)

    def create_refund(self, body: dict[str, Any], idempotency_key: str) -> Reply:
        return self._post("/refunds", json=body, headers={"Idempotency-Key": idempotency_key})

    # ------------------------------------------------------------------- tickets
    def tickets(self, **filters: Any) -> Reply:
        return self._get("/tickets", **filters)

    def ticket(self, reference: str) -> Reply:
        return self._get(f"/tickets/{_id(reference)}")

    def create_ticket(self, body: dict[str, Any]) -> Reply:
        return self._post("/tickets", json=body)

    def update_ticket(self, reference: str, changes: dict[str, Any]) -> Reply:
        return self.request("PATCH", f"{V1}/tickets/{_id(reference)}", json=changes)

    def add_ticket_message(self, reference: str, body: str, *, internal: bool = False) -> Reply:
        return self._post(f"/tickets/{_id(reference)}/messages", json={"body": body, "internal": internal})

    def escalate_ticket(self, reference: str, reason: str, priority: str | None = None) -> Reply:
        return self._post(f"/tickets/{_id(reference)}/escalate",
                          json={"reason": reason, "priority": priority})

    # ----------------------------------------------------------------- approvals
    def pending_approvals(self, **page: Any) -> Reply:
        return self._get("/approvals/pending", **page)

    def approval(self, approval_id: str) -> Reply:
        return self._get(f"/approvals/{_id(approval_id)}")

    def decide_approval(self, approval_id: str, *, approve: bool, reason: str) -> Reply:
        action = "approve" if approve else "reject"
        # Resuming the paused conversation can take as long as a chat turn.
        return self._post(f"/approvals/{_id(approval_id)}/{action}", json={"reason": reason},
                          timeout=self.settings.chat_timeout)

    # ------------------------------------------------------------ knowledge base
    def documents(self, **filters: Any) -> Reply:
        return self._get("/knowledge-base/documents", **filters)

    def upload_document(
        self, filename: str, content: bytes, content_type: str, fields: dict[str, str]
    ) -> Reply:
        return self._post("/knowledge-base/documents", form=fields,
                          files={"file": (filename, content, content_type)},
                          timeout=self.settings.upload_timeout)

    def delete_document(self, document_id: str) -> Reply:
        return self.request("DELETE", f"{V1}/knowledge-base/documents/{_id(document_id)}")

    def search_documents(self, query: str, *, include_internal: bool, category: str | None) -> Reply:
        return self._post("/knowledge-base/search", json={
            "query": query, "include_internal": include_internal, "category": category,
        })
