"""Prompt templates, one module per use case."""

from app.core.prompts.base import SAFETY_RULES, PromptTemplate, data_block, render_blocks
from app.core.prompts.classification import CLASSIFICATION_PROMPT
from app.core.prompts.escalation import ESCALATION_PROMPT
from app.core.prompts.knowledge_base import KNOWLEDGE_PROMPT
from app.core.prompts.order import ORDER_PROMPT
from app.core.prompts.payment import PAYMENT_PROMPT
from app.core.prompts.refund import REFUND_PROMPT
from app.core.prompts.response import RESPONSE_PROMPT
from app.core.prompts.sentiment import SENTIMENT_PROMPT

ALL_PROMPTS: tuple[PromptTemplate, ...] = (
    CLASSIFICATION_PROMPT,
    SENTIMENT_PROMPT,
    RESPONSE_PROMPT,
    ORDER_PROMPT,
    PAYMENT_PROMPT,
    REFUND_PROMPT,
    KNOWLEDGE_PROMPT,
    ESCALATION_PROMPT,
)

__all__ = [
    "ALL_PROMPTS",
    "CLASSIFICATION_PROMPT",
    "ESCALATION_PROMPT",
    "KNOWLEDGE_PROMPT",
    "ORDER_PROMPT",
    "PAYMENT_PROMPT",
    "REFUND_PROMPT",
    "RESPONSE_PROMPT",
    "SAFETY_RULES",
    "SENTIMENT_PROMPT",
    "PromptTemplate",
    "data_block",
    "render_blocks",
]
