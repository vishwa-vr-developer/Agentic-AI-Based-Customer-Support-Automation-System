"""Offline doubles for Gemini tests: real SDK response/error types, mocked network."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock

from google.genai import errors, types

from app.core.gemini_config import GeminiSettings
from app.services.gemini_service import GeminiService

FAKE_KEY = "AIzaFAKE-unit-test-key-0000000000000000"


def settings(**overrides: Any) -> GeminiSettings:
    """Fully specified settings, independent of the developer's .env and environment."""
    values: dict[str, Any] = {
        "gemini_api_key": FAKE_KEY,
        "gemini_model": "gemini-3.8-flash",
        "gemini_embedding_model": "gemini-embedding-2",
        "gemini_temperature": 0.2,
        "gemini_max_output_tokens": 2048,
        "gemini_timeout": 60,
        "gemini_max_retries": 3,
        "gemini_thinking_level": None,
    }
    values.update(overrides)
    return GeminiSettings(_env_file=None, **values)


def response(text: str | dict[str, Any] | None, finish: str = "STOP") -> types.GenerateContentResponse:
    if isinstance(text, dict):
        text = json.dumps(text)
    parts = [types.Part(text=text)] if text is not None else []
    return types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(role="model", parts=parts),
                finish_reason=types.FinishReason[finish],
            )
        ],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=11, candidates_token_count=7
        ),
    )


def embeddings(*vectors: list[float]) -> types.EmbedContentResponse:
    return types.EmbedContentResponse(embeddings=[types.ContentEmbedding(values=v) for v in vectors])


def api_error(code: int, status: str = "ERROR", message: str = "provider detail") -> errors.APIError:
    cls = errors.ServerError if code >= 500 else errors.ClientError
    return cls(code, {"error": {"code": code, "status": status, "message": message}})


def service(*results: Any, **setting_overrides: Any) -> tuple[GeminiService, MagicMock, list[float]]:
    """GeminiService whose generate_content returns/raises ``results`` in order."""
    client = MagicMock()
    client.models.generate_content.side_effect = list(results)
    sleeps: list[float] = []
    gemini = GeminiService(settings(**setting_overrides), client=client, sleep=sleeps.append)
    return gemini, client, sleeps


def sent(client: MagicMock) -> dict[str, Any]:
    """Keyword arguments of the last generate_content call."""
    return client.models.generate_content.call_args.kwargs
