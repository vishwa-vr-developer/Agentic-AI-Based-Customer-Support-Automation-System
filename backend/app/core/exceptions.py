"""Application-level exception hierarchy.

Messages carried by these exceptions are safe to show to callers: they never
contain credentials, connection strings or raw driver errors. Raw errors are
chained (``raise ... from exc``) and logged server-side only.
"""

from __future__ import annotations


class AppError(Exception):
    """Base class for all application errors."""


class ConfigurationError(AppError):
    """Required configuration is missing or invalid."""


class DatabaseError(AppError):
    """A database operation failed."""


class DatabaseConnectionError(DatabaseError):
    """The database server could not be reached or authenticated against."""


class PgVectorUnavailableError(DatabaseError):
    """The pgvector extension is not installed or cannot be enabled."""


class EmbeddingDimensionError(AppError, ValueError):
    """An embedding does not match the configured vector dimension."""


class InvalidSearchParameterError(AppError, ValueError):
    """A vector-search parameter is out of its allowed range."""


class InvalidInputError(AppError, ValueError):
    """Caller-supplied input to a service is empty or unusable."""


class AuthenticationError(AppError):
    """The caller could not be identified."""


# --------------------------------------------------------------------------- #
# Gemini
# --------------------------------------------------------------------------- #
class GeminiError(AppError):
    """Base class for Gemini failures. ``retryable`` marks transient conditions."""

    retryable: bool = False
    default_message = "The AI service request failed"

    def __init__(self, message: str | None = None, *, status_code: int | None = None) -> None:
        super().__init__(message or self.default_message)
        self.status_code = status_code


class GeminiAuthenticationError(GeminiError):
    default_message = "The AI service rejected the configured credentials"


class GeminiRateLimitError(GeminiError):
    retryable = True
    default_message = "The AI service rate limit was reached"


class GeminiQuotaExceededError(GeminiRateLimitError):
    """A daily/billing quota is exhausted: retrying soon will not help."""

    retryable = False
    default_message = "The AI service quota is exhausted"


class GeminiTimeoutError(GeminiError):
    retryable = True
    default_message = "The AI service did not respond in time"


class GeminiConnectionError(GeminiError):
    retryable = True
    default_message = "Could not reach the AI service"


class GeminiServiceUnavailableError(GeminiError):
    retryable = True
    default_message = "The AI service is temporarily unavailable"


class GeminiModelError(GeminiError):
    default_message = "The configured AI model is unavailable or rejected the request"


class GeminiContentBlockedError(GeminiError):
    default_message = "The AI service declined to answer this request"


class GeminiResponseValidationError(GeminiError):
    default_message = "The AI service returned an invalid response"


def is_provider_outage(exc: BaseException) -> bool:
    """True if the next model call would fail the same way (not just this input or output)."""
    if isinstance(exc, (GeminiContentBlockedError, GeminiResponseValidationError)):
        return False
    return isinstance(exc, (GeminiError, ConfigurationError))


# --------------------------------------------------------------------------- #
# Agent workflow
# --------------------------------------------------------------------------- #
class WorkflowError(AppError):
    """The agent workflow could not be executed."""


class CheckpointError(WorkflowError):
    """Workflow state could not be loaded or saved."""


class HumanReviewError(WorkflowError):
    """A human-review action is not allowed or there is nothing to review."""


class ConversationAccessError(WorkflowError):
    """The caller may not access this conversation."""


# --------------------------------------------------------------------------- #
# Knowledge base / RAG
# --------------------------------------------------------------------------- #
class RagError(AppError):
    """Base class for knowledge-base failures."""


class DocumentValidationError(RagError, ValueError):
    """The file is not an acceptable knowledge-base document."""


class DocumentExtractionError(DocumentValidationError):
    """No usable text could be extracted from the document."""


class DocumentNotFoundError(RagError):
    """The knowledge document does not exist."""


class KnowledgeAccessError(RagError):
    """The caller may not administer the knowledge base."""


class RetrievalError(RagError):
    """Knowledge retrieval could not be performed."""


# --------------------------------------------------------------------------- #
# Business operations (Phase 6)
# --------------------------------------------------------------------------- #
class BusinessError(AppError):
    """Base class for business-rule failures."""


class RecordNotFoundError(BusinessError):
    """The record does not exist (or is not visible to the caller)."""


class AuthorizationError(BusinessError):
    """The actor may not perform this operation."""


class InvalidTransitionError(BusinessError, ValueError):
    """The requested status change is not allowed."""


class ConflictError(BusinessError):
    """The operation conflicts with an existing record."""
