"""LangChain adapters (offline)."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

from langchain_core.embeddings import Embeddings
from langchain_core.language_models.chat_models import BaseChatModel

from app.schemas.ai import IntentClassification
from app.services.embedding_service import EmbeddingTask
from app.services.langchain_gemini import GeminiEmbeddings, build_chat_model, get_structured_chat_model
from tests.fixtures import ai_fakes as fake


def test_chat_model_is_configured_from_settings() -> None:
    llm = build_chat_model(fake.settings(gemini_max_retries=2))
    assert isinstance(llm, BaseChatModel)
    assert llm.model.endswith("gemini-3.8-flash")
    assert llm.temperature is None  # deprecated for this model
    assert llm.max_retries == 3 and llm.timeout == 60 and llm.max_output_tokens == 2048


def test_chat_model_sends_temperature_to_older_models() -> None:
    assert build_chat_model(fake.settings(gemini_model="gemini-2.5-flash-lite")).temperature == 0.2


def test_structured_chat_model_parses_into_pydantic() -> None:
    llm = build_chat_model(fake.settings())
    llm.client = MagicMock()
    llm.client.models.generate_content.return_value = fake.response(
        json.dumps({"intent": "REFUND_REQUEST", "confidence": 0.9, "explanation": "wants money back"})
    )
    result = get_structured_chat_model(IntentClassification, llm).invoke("refund please")
    assert isinstance(result, IntentClassification) and result.intent == "REFUND_REQUEST"


def test_embeddings_adapter_delegates_with_correct_tasks() -> None:
    service = MagicMock()
    service.generate_embeddings.return_value = [[1.0]]
    service.generate_embedding.return_value = [2.0]
    adapter = GeminiEmbeddings(service)
    assert isinstance(adapter, Embeddings)
    assert adapter.embed_documents(["d"]) == [[1.0]]
    assert adapter.embed_query("q") == [2.0]
    service.generate_embeddings.assert_called_once_with(["d"], task=EmbeddingTask.DOCUMENT)
    service.generate_embedding.assert_called_once_with("q", task=EmbeddingTask.QUERY)
