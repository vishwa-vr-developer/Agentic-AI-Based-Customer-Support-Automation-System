"""Reusable Gemini text and structured generation on the official ``google-genai`` SDK.

Uses ``models.generate_content``. Stateless apart from the shared client, so one
instance can serve every future LangGraph node.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Generic, TypeVar

from google import genai
from google.genai import types
from pydantic import BaseModel, ValidationError

from app.core.exceptions import (
    AppError,
    GeminiContentBlockedError,
    GeminiResponseValidationError,
    InvalidInputError,
)
from app.core.gemini_config import (
    GeminiSettings,
    get_gemini_settings,
    supports_sampling_parameters,
    supports_thinking_level,
)
from app.core.prompts.base import render_blocks
from app.schemas.ai import GenerationResult
from app.services.gemini_client import (
    call_with_retry,
    create_gemini_client,
    get_gemini_client,
    map_gemini_error,
)

logger = logging.getLogger(__name__)

ModelT = TypeVar("ModelT", bound=BaseModel)

_BLOCKED_FINISH_REASONS = {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII"}


@dataclass(frozen=True)
class StructuredResult(Generic[ModelT]):
    data: ModelT
    meta: GenerationResult


@dataclass
class GeminiHealth:
    configured: bool = False
    generation_model: str = ""
    generation_model_ok: bool = False
    embedding_model: str = ""
    embedding_model_ok: bool = False
    errors: list[str] = field(default_factory=list)

    @property
    def healthy(self) -> bool:
        return self.configured and self.generation_model_ok and self.embedding_model_ok


class GeminiService:
    """Text, structured and context-grounded generation."""

    def __init__(
        self,
        settings: GeminiSettings | None = None,
        client: genai.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.settings = settings or get_gemini_settings()
        self._client = client
        self._own_settings = settings is not None
        self._sleep = sleep

    @property
    def client(self) -> genai.Client:
        """Created lazily so a missing key surfaces at call time, not at import."""
        if self._client is None:
            self._client = create_gemini_client(self.settings) if self._own_settings else get_gemini_client()
        return self._client

    # ------------------------------------------------------------------ config
    def _config(
        self,
        model: str,
        *,
        system_instruction: str | None,
        temperature: float | None,
        max_output_tokens: int | None,
        response_model: type[BaseModel] | None = None,
    ) -> types.GenerateContentConfig:
        options: dict[str, Any] = {
            "max_output_tokens": max_output_tokens or self.settings.gemini_max_output_tokens,
        }
        if system_instruction:
            options["system_instruction"] = system_instruction
        if supports_sampling_parameters(model):
            options["temperature"] = self.settings.gemini_temperature if temperature is None else temperature
        elif temperature is not None:
            logger.info("temperature ignored: model %s no longer accepts sampling parameters", model)
        if self.settings.gemini_thinking_level and supports_thinking_level(model):
            options["thinking_config"] = types.ThinkingConfig(
                thinking_level=self.settings.gemini_thinking_level.upper()
            )
        if response_model is not None:
            options["response_mime_type"] = "application/json"
            options["response_json_schema"] = response_model.model_json_schema()
        return types.GenerateContentConfig(**options)

    # ------------------------------------------------------------------ calls
    def _generate(self, prompt: str, config_kwargs: dict[str, Any]) -> GenerationResult:
        if not prompt or not prompt.strip():
            raise InvalidInputError("The prompt must not be empty")
        model = self.settings.require_model()
        config = self._config(model, **config_kwargs)
        client = self.client
        started = time.perf_counter()
        response, attempts = call_with_retry(
            lambda: client.models.generate_content(model=model, contents=prompt, config=config),
            description=f"generate_content[{model}]",
            max_retries=self.settings.gemini_max_retries,
            sleep=self._sleep,
        )
        latency_ms = round((time.perf_counter() - started) * 1000, 1)
        result = self._parse(response, model, latency_ms, attempts)
        logger.info(
            "generate_content[%s] ok in %.0fms attempts=%d finish=%s tokens(in=%s out=%s thought=%s)",
            model, latency_ms, attempts, result.finish_reason,
            result.input_tokens, result.output_tokens, result.thinking_tokens,
        )
        return result

    @staticmethod
    def _parse(response: types.GenerateContentResponse, model: str, latency_ms: float, attempts: int) -> GenerationResult:
        feedback = response.prompt_feedback
        if feedback is not None and feedback.block_reason:
            logger.warning("Prompt blocked: %s", feedback.block_reason)
            raise GeminiContentBlockedError()
        if not response.candidates:
            raise GeminiResponseValidationError("The AI service returned no answer")
        reason = response.candidates[0].finish_reason
        finish = getattr(reason, "name", reason)
        if finish in _BLOCKED_FINISH_REASONS:
            logger.warning("Answer blocked: %s", finish)
            raise GeminiContentBlockedError()
        text = (response.text or "").strip()
        if not text:
            if finish == "MAX_TOKENS":
                # Thinking tokens count against max_output_tokens.
                raise GeminiResponseValidationError(
                    "The output limit was used up before an answer was produced; raise "
                    "GEMINI_MAX_OUTPUT_TOKENS or lower GEMINI_THINKING_LEVEL"
                )
            raise GeminiResponseValidationError("The AI service returned an empty answer")
        usage = response.usage_metadata
        return GenerationResult(
            text=text,
            model=model,
            finish_reason=finish,
            truncated=finish == "MAX_TOKENS",
            input_tokens=getattr(usage, "prompt_token_count", None),
            output_tokens=getattr(usage, "candidates_token_count", None),
            thinking_tokens=getattr(usage, "thoughts_token_count", None),
            latency_ms=latency_ms,
            attempts=attempts,
        )

    # ------------------------------------------------------------------ public
    def generate_response(
        self,
        user_message: str,
        *,
        system_instruction: str | None = None,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
    ) -> GenerationResult:
        """Generate plain text from a user message and optional system instruction."""
        return self._generate(
            user_message,
            {
                "system_instruction": system_instruction,
                "temperature": temperature,
                "max_output_tokens": max_output_tokens,
            },
        )

    def generate_structured_response(
        self,
        user_message: str,
        response_model: type[ModelT],
        *,
        system_instruction: str | None = None,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
        validator: Callable[[ModelT], None] | None = None,
        validation_retries: int = 1,
    ) -> StructuredResult[ModelT]:
        """Generate JSON constrained by ``response_model`` and validate it with Pydantic.

        ``validator`` may raise ``ValueError`` for domain checks. Invalid output is
        regenerated ``validation_retries`` times before raising
        :class:`GeminiResponseValidationError`.
        """
        kwargs = {
            "system_instruction": system_instruction,
            "temperature": temperature,
            "max_output_tokens": max_output_tokens,
            "response_model": response_model,
        }
        last_error: Exception | None = None
        for attempt in range(1, validation_retries + 2):
            meta = self._generate(user_message, kwargs)
            try:
                if meta.truncated:
                    raise ValueError("output truncated")
                data = response_model.model_validate_json(meta.text)
                if validator is not None:
                    validator(data)
                return StructuredResult(data=data, meta=meta)
            except (ValidationError, ValueError) as exc:
                last_error = exc
                # Only the error type is logged: details would echo model output.
                logger.warning(
                    "Invalid structured output for %s (attempt %d): %s",
                    response_model.__name__, attempt, type(exc).__name__,
                )
        raise GeminiResponseValidationError() from last_error

    def generate_with_context(
        self,
        user_message: str,
        context: Mapping[str, Any],
        *,
        system_instruction: str | None = None,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
    ) -> GenerationResult:
        """Generate text with context delivered as delimited, untrusted data blocks."""
        if not user_message or not user_message.strip():
            raise InvalidInputError("The user message must not be empty")
        prompt = render_blocks({**context, "customer_message": user_message})
        return self.generate_response(
            prompt,
            system_instruction=system_instruction,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
        )

    def health_check(self) -> GeminiHealth:
        """Check credentials and model access with metadata lookups (no tokens consumed).

        Never raises; problems are listed in ``errors`` with safe messages.
        """
        health = GeminiHealth(
            generation_model=self.settings.gemini_model,
            embedding_model=self.settings.gemini_embedding_model,
        )
        try:
            self.settings.require_api_key()
            client = self.client
            health.configured = True
        except AppError as exc:
            health.errors.append(str(exc))
            return health

        for attribute, name, action in (
            ("generation_model_ok", health.generation_model, "generateContent"),
            ("embedding_model_ok", health.embedding_model, "embedContent"),
        ):
            if not name:
                health.errors.append(f"model for {action} is not configured")
                continue
            try:
                info = client.models.get(model=name)
                actions = info.supported_actions
                if actions and action not in actions:
                    health.errors.append(f"{name} does not support {action}")
                else:
                    setattr(health, attribute, True)
            except Exception as exc:  # report every failure, never raise
                error = map_gemini_error(exc)
                health.errors.append(f"{name}: {type(error).__name__}")
        return health
