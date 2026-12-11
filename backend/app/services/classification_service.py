"""Customer intent classification. Pure language understanding: no database access."""

from __future__ import annotations

import logging
from collections.abc import Sequence

from app.core.exceptions import InvalidInputError
from app.core.prompts import CLASSIFICATION_PROMPT, render_blocks
from app.schemas.ai import IntentClassification
from app.services.gemini_service import GeminiService

logger = logging.getLogger(__name__)

AMBIGUITY_THRESHOLD = 0.6
MAX_MESSAGE_CHARS = 4000
MAX_HISTORY_ITEMS = 6

_IDENTIFIER_FIELDS = ("order_number", "payment_reference", "ticket_number", "tracking_number")


class ClassificationService:
    def __init__(self, gemini: GeminiService | None = None) -> None:
        self.gemini = gemini or GeminiService()

    def classify(self, message: str, *, history: Sequence[str] = ()) -> IntentClassification:
        """Classify ``message`` into one of the seven intent categories.

        Raises:
            InvalidInputError: empty message.
            GeminiError: the model call failed or kept returning invalid output.
        """
        if not message or not message.strip():
            raise InvalidInputError("The customer message must not be empty")
        message = message.strip()[:MAX_MESSAGE_CHARS]
        recent = [h[:MAX_MESSAGE_CHARS] for h in list(history)[-MAX_HISTORY_ITEMS:]]
        prompt = render_blocks({"conversation_history": recent, "customer_message": message})
        result = self.gemini.generate_structured_response(
            prompt,
            IntentClassification,
            system_instruction=CLASSIFICATION_PROMPT.system_instruction(),
        ).data
        self._drop_ungrounded_identifiers(result, " ".join([message, *recent]))
        return result

    @staticmethod
    def is_ambiguous(result: IntentClassification) -> bool:
        return result.confidence < AMBIGUITY_THRESHOLD

    @staticmethod
    def _drop_ungrounded_identifiers(result: IntentClassification, source: str) -> None:
        """Remove identifiers the model produced that do not appear in the customer's text."""
        haystack = source.lower()
        for name in _IDENTIFIER_FIELDS:
            value = getattr(result.entities, name)
            if value and value.lower() not in haystack:
                logger.warning("Dropped ungrounded entity: %s", name)
                setattr(result.entities, name, None)
