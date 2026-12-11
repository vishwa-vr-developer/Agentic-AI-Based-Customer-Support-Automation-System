"""Customer sentiment analysis.

The output is a *signal*. ``escalation_recommended`` never escalates anything by itself;
the LangGraph workflow (Phase 4) combines it with other evidence.
"""

from __future__ import annotations

from collections.abc import Sequence

from app.core.exceptions import InvalidInputError
from app.core.prompts import SENTIMENT_PROMPT, render_blocks
from app.schemas.ai import SentimentAnalysis
from app.services.gemini_service import GeminiService

MAX_MESSAGE_CHARS = 4000
MAX_HISTORY_ITEMS = 6


class SentimentService:
    def __init__(self, gemini: GeminiService | None = None) -> None:
        self.gemini = gemini or GeminiService()

    def analyze(self, message: str, *, history: Sequence[str] = ()) -> SentimentAnalysis:
        if not message or not message.strip():
            raise InvalidInputError("The customer message must not be empty")
        prompt = render_blocks(
            {
                "conversation_history": [h[:MAX_MESSAGE_CHARS] for h in list(history)[-MAX_HISTORY_ITEMS:]],
                "customer_message": message.strip()[:MAX_MESSAGE_CHARS],
            }
        )
        return self.gemini.generate_structured_response(
            prompt, SentimentAnalysis, system_instruction=SENTIMENT_PROMPT.system_instruction()
        ).data
