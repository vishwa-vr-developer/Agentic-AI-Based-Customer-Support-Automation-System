"""Pydantic contracts for the AI services.

Models used as Gemini ``response_json_schema`` avoid constraints the API may ignore
(such as string lengths); such limits are enforced by validators instead.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class GenerationResult(BaseModel):
    """Consistent result of a text-generation call."""

    text: str
    model: str
    finish_reason: str | None = None
    truncated: bool = False
    input_tokens: int | None = None
    output_tokens: int | None = None
    thinking_tokens: int | None = None
    latency_ms: float = 0.0
    attempts: int = 1


# --------------------------------------------------------------------------- #
# Intent classification
# --------------------------------------------------------------------------- #
class IntentCategory(StrEnum):
    ORDER_TRACKING = "ORDER_TRACKING"
    PAYMENT_ISSUE = "PAYMENT_ISSUE"
    REFUND_REQUEST = "REFUND_REQUEST"
    PRODUCT_COMPLAINT = "PRODUCT_COMPLAINT"
    TECHNICAL_SUPPORT = "TECHNICAL_SUPPORT"
    ACCOUNT_ISSUE = "ACCOUNT_ISSUE"
    GENERAL_QUERY = "GENERAL_QUERY"


class ExtractedEntities(BaseModel):
    """Identifiers mentioned by the customer. Unverified until checked in the database."""

    order_number: str | None = None
    payment_reference: str | None = None
    ticket_number: str | None = None
    tracking_number: str | None = None
    product_name: str | None = None
    amount: float | None = None


class IntentClassification(BaseModel):
    intent: IntentCategory
    confidence: float = Field(ge=0.0, le=1.0)
    explanation: str = Field(description="One short sentence justifying the category")
    entities: ExtractedEntities = Field(default_factory=ExtractedEntities)
    missing_information: list[str] = Field(
        default_factory=list, description="Details still needed to resolve the request"
    )

    @field_validator("explanation")
    @classmethod
    def _shorten(cls, value: str) -> str:
        return value.strip()[:300]


# --------------------------------------------------------------------------- #
# Sentiment
# --------------------------------------------------------------------------- #
class Sentiment(StrEnum):
    POSITIVE = "POSITIVE"
    NEUTRAL = "NEUTRAL"
    NEGATIVE = "NEGATIVE"


class Level(StrEnum):
    NONE = "NONE"
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class SentimentAnalysis(BaseModel):
    sentiment: Sentiment
    confidence: float = Field(ge=0.0, le=1.0)
    frustration_level: Level
    anger_level: Level
    urgency: Level
    dissatisfaction: bool
    escalation_recommended: bool = Field(
        description="Advisory only; the workflow, not the model, decides escalation"
    )
    explanation: str

    @field_validator("explanation")
    @classmethod
    def _shorten(cls, value: str) -> str:
        return value.strip()[:300]


# --------------------------------------------------------------------------- #
# Response generation
# --------------------------------------------------------------------------- #
class ResponseDomain(StrEnum):
    GENERAL = "general"
    ORDER = "order"
    PAYMENT = "payment"
    REFUND = "refund"
    KNOWLEDGE = "knowledge"


class KnowledgeSnippet(BaseModel):
    source: str = Field(min_length=1, description="Citation label, e.g. 'Return Policy, p.2'")
    content: str = Field(min_length=1)


class SpecialistResult(BaseModel):
    summary: str = Field(min_length=1)
    verified: bool = False  # True only when derived from database/tool data


class ResponseContext(BaseModel):
    """Everything the response writer may rely on, separated by trust level."""

    model_config = ConfigDict(extra="forbid")

    verified_data: dict[str, Any] = Field(default_factory=dict)
    knowledge: list[KnowledgeSnippet] = Field(default_factory=list)
    specialist_results: list[SpecialistResult] = Field(default_factory=list)
    unverified_information: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    tone_guidance: str | None = None  # style hint from trusted code; not a fact


class CustomerReplyDraft(BaseModel):
    """Structured output requested from the model."""

    reply: str = Field(description="The message to show the customer")
    next_steps: list[str] = Field(default_factory=list)
    used_sources: list[str] = Field(default_factory=list)
    information_missing: bool = False

    @field_validator("reply")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("reply must not be empty")
        return value.strip()


class CustomerResponse(CustomerReplyDraft):
    model: str = ""
    latency_ms: float = 0.0
