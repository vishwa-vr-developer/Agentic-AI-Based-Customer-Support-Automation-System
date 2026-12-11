"""Shared Gemini client, SDK error mapping and the single retry layer.

SDK-level retries are left disabled (no ``retry_options``) so that attempts are not
multiplied and every retry is logged here.
"""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable
from functools import lru_cache
from typing import TypeVar

import httpx
from google import genai
from google.genai import errors, types

from app.core.exceptions import (
    GeminiAuthenticationError,
    GeminiConnectionError,
    GeminiError,
    GeminiModelError,
    GeminiQuotaExceededError,
    GeminiRateLimitError,
    GeminiServiceUnavailableError,
    GeminiTimeoutError,
)
from app.core.gemini_config import GeminiSettings, get_gemini_settings

try:  # google-genai >= 3 uses httpx2 as its transport
    import httpx2
except ImportError:  # pragma: no cover
    httpx2 = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

T = TypeVar("T")

MAX_BACKOFF_SECONDS = 30.0

_HTTP_LIBS = [lib for lib in (httpx, httpx2) if lib is not None]
_TIMEOUTS: tuple[type[BaseException], ...] = (TimeoutError, *(lib.TimeoutException for lib in _HTTP_LIBS))
_TRANSPORT: tuple[type[BaseException], ...] = (ConnectionError, *(lib.TransportError for lib in _HTTP_LIBS))


def create_gemini_client(settings: GeminiSettings) -> genai.Client:
    client = genai.Client(
        api_key=settings.require_api_key(),
        vertexai=False,  # Gemini Developer API, regardless of ambient Google env variables
        http_options=types.HttpOptions(timeout=settings.gemini_timeout * 1000),  # milliseconds
    )
    logger.info("Gemini client initialised (timeout=%ss)", settings.gemini_timeout)
    return client


@lru_cache
def get_gemini_client() -> genai.Client:
    """One client (and connection pool) per process."""
    return create_gemini_client(get_gemini_settings())


def map_gemini_error(exc: BaseException) -> GeminiError:
    """Translate SDK/transport exceptions into safe application exceptions.

    The provider's message is inspected for classification but never copied into the
    returned exception.
    """
    if isinstance(exc, GeminiError):
        return exc
    if isinstance(exc, errors.APIError):
        code = exc.code
        detail = f"{exc.status or ''} {exc.message or ''} {exc.details or ''}".lower()
        if code in (401, 403) or "api key not valid" in detail or "api_key_invalid" in detail:
            return GeminiAuthenticationError(status_code=code)
        if code == 429:
            # Per-minute limits also say "check your plan and billing details", so only an
            # explicit per-day quota id counts as exhausted.
            if "perday" in detail or "per day" in detail:
                return GeminiQuotaExceededError(status_code=code)
            return GeminiRateLimitError(status_code=code)
        if code in (408, 504):
            return GeminiTimeoutError(status_code=code)
        if code >= 500:
            return GeminiServiceUnavailableError(status_code=code)
        return GeminiModelError(status_code=code)  # 400 / 404 and other client errors
    if isinstance(exc, _TIMEOUTS):
        return GeminiTimeoutError()
    if isinstance(exc, _TRANSPORT):
        return GeminiConnectionError()
    return GeminiError()


def backoff_delay(retry_number: int) -> float:
    """Exponential backoff (1, 2, 4, ... seconds) with jitter, capped."""
    return min(MAX_BACKOFF_SECONDS, 2.0 ** (retry_number - 1)) + random.uniform(0, 0.5)


def call_with_retry(
    operation: Callable[[], T],
    *,
    description: str,
    max_retries: int,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[T, int]:
    """Run ``operation``, retrying transient failures. Returns ``(result, attempts)``.

    Raises the mapped :class:`GeminiError` (original exception chained).
    """
    attempt = 0
    while True:
        attempt += 1
        try:
            return operation(), attempt
        except Exception as exc:
            error = map_gemini_error(exc)
            if not error.retryable or attempt > max_retries:
                logger.error(
                    "%s failed after %d attempt(s): %s (status=%s, cause=%s)",
                    description, attempt, type(error).__name__, error.status_code, type(exc).__name__,
                )
                raise error from exc
            delay = backoff_delay(attempt)
            logger.warning(
                "%s attempt %d failed: %s (status=%s); retrying in %.1fs",
                description, attempt, type(error).__name__, error.status_code, delay,
            )
            sleep(delay)
