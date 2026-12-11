"""LangChain adapters for LangGraph (Phase 4) and RAG (Phase 5).

* Chat: ``ChatGoogleGenerativeAI`` configured from the same settings. It manages its own
  SDK client, so one cached instance is shared by the whole process.
* Embeddings: a LangChain ``Embeddings`` wrapper over :class:`EmbeddingService`, so
  LangChain code gets the same dimension, task handling, retries and client.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from langchain_core.embeddings import Embeddings
from langchain_core.runnables import Runnable
from langchain_google_genai import ChatGoogleGenerativeAI
from pydantic import BaseModel

from app.core.gemini_config import (
    GeminiSettings,
    get_gemini_settings,
    supports_sampling_parameters,
    supports_thinking_level,
)
from app.services.embedding_service import EmbeddingService, EmbeddingTask


def build_chat_model(settings: GeminiSettings) -> ChatGoogleGenerativeAI:
    model = settings.require_model()
    options: dict[str, Any] = {
        "model": model,
        "google_api_key": settings.require_api_key(),
        "vertexai": False,
        "max_output_tokens": settings.gemini_max_output_tokens,
        "timeout": settings.gemini_timeout,
        # The integration's max_retries is the TOTAL number of attempts.
        "max_retries": settings.gemini_max_retries + 1,
    }
    if supports_sampling_parameters(model):
        options["temperature"] = settings.gemini_temperature
    if settings.gemini_thinking_level and supports_thinking_level(model):
        options["thinking_level"] = settings.gemini_thinking_level
    return ChatGoogleGenerativeAI(**options)


@lru_cache
def get_chat_model() -> ChatGoogleGenerativeAI:
    return build_chat_model(get_gemini_settings())


def get_structured_chat_model(
    schema: type[BaseModel], model: ChatGoogleGenerativeAI | None = None
) -> Runnable:
    """Chat model whose output is parsed into ``schema`` using Gemini's JSON-schema mode."""
    return (model or get_chat_model()).with_structured_output(schema, method="json_schema")


class GeminiEmbeddings(Embeddings):
    def __init__(self, service: EmbeddingService | None = None) -> None:
        self.service = service or EmbeddingService()

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self.service.generate_embeddings(texts, task=EmbeddingTask.DOCUMENT)

    def embed_query(self, text: str) -> list[float]:
        return self.service.generate_embedding(text, task=EmbeddingTask.QUERY)
