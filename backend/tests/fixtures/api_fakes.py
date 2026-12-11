"""The real API over the fictional shop: real PostgreSQL (rolled back), mocked Gemini."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver

from app.api.dependencies import Container
from app.core.config import ApiSettings
from app.core.security import create_access_token, hash_password
from app.main import create_app
from app.models import User
from app.rag.ingestion_service import IngestionService
from app.services.agent_service import AgentService
from app.tools.toolkit import SupportTools
from app.workflows.tracing import SqlTraceRecorder
from tests.fixtures.agent_fakes import FakeBrain, classification, make_deps
from tests.fixtures.business_fakes import Shop, rules
from tests.fixtures.rag_fakes import lexical_embeddings, rag_settings

SECRET = "test-only-signing-key-that-is-long-enough-0123456789"
PASSWORD = "correct-horse-battery"
_PASSWORD_HASH = hash_password(PASSWORD)  # once: Argon2 is deliberately slow


def api_settings(**overrides: Any) -> ApiSettings:
    """Defaults only: independent of the developer's .env."""
    values: dict[str, Any] = {"secret_key": SECRET, "log_level": "WARNING", "rate_limit_enabled": False}
    return ApiSettings(_env_file=None, **(values | overrides))


@dataclass
class Api:
    shop: Shop
    brain: FakeBrain
    client: TestClient
    container: Container

    # ------------------------------------------------------------- identities
    def token(self, user_id: uuid.UUID) -> dict[str, str]:
        return {"Authorization": f"Bearer {create_access_token(user_id, self.container.settings)}"}

    @property
    def me(self) -> dict[str, str]:
        return self.token(self.shop.customer.user_id)

    @property
    def stranger(self) -> dict[str, str]:
        return self.token(self.shop.other.user_id)

    @property
    def agent(self) -> dict[str, str]:
        return self.token(self.shop.agent.id)

    @property
    def admin(self) -> dict[str, str]:
        return self.token(self.shop.admin.id)

    def set_user(self, user_id: uuid.UUID, **values: Any) -> str:
        """Change a stored user; returns the email."""
        with self.shop.factory() as session:
            user = session.get(User, user_id)
            for name, value in values.items():
                setattr(user, name, value)
            session.commit()
            return user.email

    def with_password(self, user_id: uuid.UUID) -> str:
        return self.set_user(user_id, hashed_password=_PASSWORD_HASH)

    # --------------------------------------------------------------- requests
    def get(self, path: str, who: dict[str, str] | None = None, **kwargs: Any):
        return self.client.get(f"/api/v1{path}", headers=who or self.me, **kwargs)

    def post(self, path: str, who: dict[str, str] | None = None, *, headers: dict | None = None, **kwargs: Any):
        return self.client.post(f"/api/v1{path}", headers=(who or self.me) | (headers or {}), **kwargs)

    def data(self, response, status: int = 200) -> Any:
        assert response.status_code == status, response.text
        body = response.json()
        assert body["success"] is True and body["error"] is None
        return body["data"]

    def chat(self, message: str, conversation: str | None = None, who: dict[str, str] | None = None):
        return self.post("/chat", who, json={"message": message, "conversation_id": conversation})

    def refund(self, order_number: str, key: str = "request-key-0001", who: dict | None = None, **body: Any):
        body = {"order_number": order_number, "reason_code": "DEFECTIVE_ITEM"} | body
        return self.post("/refunds", who, headers={"Idempotency-Key": key}, json=body)

    def expect(self, intent: str, **entities: Any) -> None:
        """What the (fake) classifier answers for the next messages."""
        self.brain.classification = classification(intent, **entities)


def build_api(
    shop: Shop,
    storage: Path,
    *,
    checkpointer: BaseCheckpointSaver | None = None,
    brain: FakeBrain | None = None,
    business: dict[str, Any] | None = None,
    **settings: Any,
) -> Api:
    brain = brain or FakeBrain()
    rag = rag_settings(storage / "store", max_file_mb=1)
    embeddings, _ = lexical_embeddings()
    ingestion = IngestionService(shop.factory, embeddings, rag)
    from app.rag.retrieval_service import create_retrieval_service

    retrieval = create_retrieval_service(settings=rag, embeddings=embeddings, session_factory=shop.factory)
    business_rules = rules(**(business or {}))
    deps = make_deps(brain, retriever=retrieval)
    deps.tools = SupportTools.create(shop.factory, business_rules)
    container = Container(
        api_settings(**settings),
        session_factory=shop.factory,
        tools=SupportTools.create(shop.factory, business_rules, include_ids=True),
        agents=AgentService(deps, checkpointer or InMemorySaver(), SqlTraceRecorder(shop.factory)),
        ingestion=lambda: ingestion,
        retrieval=lambda: retrieval,
        rag_settings=rag,
        readiness=lambda: (True, {"database": "ok"}),
    )
    return Api(shop, brain, TestClient(create_app(container=container)), container)
