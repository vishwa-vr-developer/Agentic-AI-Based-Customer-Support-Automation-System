"""Grounded customer response generation.

Two deterministic guards complement the prompt rules:
* sensitive keys are removed from database data before it reaches the model;
* a draft mentioning an order/tracking/payment/ticket identifier that was not supplied,
  or citing a source that was not supplied, is rejected or cleaned;
* when knowledge passages are used, a draft containing a number that was not supplied
  (days, fees, limits) is rejected;
* a draft claiming an action or a completed refund, quoting the instructions or
  containing a credential is rejected (``app.core.output_guard``);
* promises to notify or contact the customer are removed, since nothing does so.
Other wording cannot be verified mechanically; it is constrained by the prompt only.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from app.core import output_guard
from app.core.exceptions import InvalidInputError
from app.core.grounding import unsupported_figures
from app.core.prompts import (
    KNOWLEDGE_PROMPT,
    ORDER_PROMPT,
    PAYMENT_PROMPT,
    REFUND_PROMPT,
    RESPONSE_PROMPT,
    PromptTemplate,
    render_blocks,
)
from app.schemas.ai import (
    CustomerReplyDraft,
    CustomerResponse,
    ResponseContext,
    ResponseDomain,
)
from app.services.gemini_service import GeminiService

logger = logging.getLogger(__name__)

MAX_MESSAGE_CHARS = 4000

_PROMPTS: dict[ResponseDomain, PromptTemplate] = {
    ResponseDomain.GENERAL: RESPONSE_PROMPT,
    ResponseDomain.ORDER: ORDER_PROMPT,
    ResponseDomain.PAYMENT: PAYMENT_PROMPT,
    ResponseDomain.REFUND: REFUND_PROMPT,
    ResponseDomain.KNOWLEDGE: KNOWLEDGE_PROMPT,
}

_SENSITIVE_KEY = re.compile(
    r"password|secret|token|api_?key|cvv|cvc|card_?number|^pan$|execution_log|agent_name|"
    r"error_message|storage_path|file_hash",
    re.IGNORECASE,
)
# Identifier formats used by this system.
_IDENTIFIER = re.compile(r"\b(?:ORD|TRK|PAY|TCK|RFD)-[A-Z0-9]+(?:-[A-Z0-9]+)*\b", re.IGNORECASE)


def strip_sensitive(value: Any) -> Any:
    """Recursively remove credential, internal-log and storage fields."""
    if isinstance(value, dict):
        return {k: strip_sensitive(v) for k, v in value.items() if not _SENSITIVE_KEY.search(str(k))}
    if isinstance(value, (list, tuple)):
        return [strip_sensitive(v) for v in value]
    return value


def _money_returned(value: Any) -> bool:
    """Whether verified records say money has actually gone back to the customer."""
    if isinstance(value, dict):
        return (
            value.get("money_returned") is True
            or str(value.get("status", "")).endswith("REFUNDED")  # payment records
            or any(_money_returned(v) for v in value.values())
        )
    return isinstance(value, (list, tuple)) and any(_money_returned(v) for v in value)


class ResponseService:
    def __init__(self, gemini: GeminiService | None = None) -> None:
        self.gemini = gemini or GeminiService()

    def generate(
        self,
        customer_query: str,
        context: ResponseContext | None = None,
        *,
        domain: ResponseDomain = ResponseDomain.GENERAL,
    ) -> CustomerResponse:
        if not customer_query or not customer_query.strip():
            raise InvalidInputError("The customer query must not be empty")
        context = context or ResponseContext()
        query = customer_query.strip()[:MAX_MESSAGE_CHARS]

        verified = strip_sensitive(context.verified_data)
        missing = list(context.missing_information)
        if domain is ResponseDomain.KNOWLEDGE and not context.knowledge:
            missing.append("No relevant company document was found")
        elif not (verified or context.knowledge or context.specialist_results):
            missing.append("No account data or policy information is available for this question")

        blocks = {
            "verified_data": verified,
            "knowledge_base": [k.model_dump() for k in context.knowledge],
            "specialist_results": [r.model_dump() for r in context.specialist_results],
            "unverified_information": context.unverified_information,
            "missing_information": missing,
            "tone_guidance": context.tone_guidance,
            "customer_message": query,
        }
        allowed = {i.upper() for i in _IDENTIFIER.findall(json.dumps(blocks, default=str))}

        supplied_text = json.dumps(blocks, default=str, ensure_ascii=False)
        system_instruction = _PROMPTS[domain].system_instruction()
        money_returned = _money_returned(verified)

        # A policy document may itself say the company writes to customers; then it is not invented.
        policy_promises = any(output_guard.promises_contact(k.content) for k in context.knowledge)

        def clean(text: str) -> str:
            return text if policy_promises else output_guard.without_contact_promises(text)

        def reject_invented_facts(draft: CustomerReplyDraft) -> None:
            if not clean(draft.reply):
                raise ValueError("response only promises to contact the customer")
            text = "\n".join([draft.reply, *draft.next_steps])
            invented = {i.upper() for i in _IDENTIFIER.findall(text)} - allowed
            if invented:
                raise ValueError("response mentions identifiers that were not supplied")
            if context.knowledge and unsupported_figures(text, supplied_text):
                raise ValueError("response states figures that were not supplied")
            if reason := output_guard.violation(
                text, system_instruction=system_instruction, money_returned=money_returned
            ):
                logger.warning("Rejected a drafted reply: it %s", reason)
                raise ValueError(reason)

        result = self.gemini.generate_structured_response(
            render_blocks(blocks),
            CustomerReplyDraft,
            system_instruction=system_instruction,
            validator=reject_invented_facts,
        )
        draft = result.data
        supplied = {k.source for k in context.knowledge}
        cited = [s for s in draft.used_sources if s in supplied]
        if len(cited) != len(draft.used_sources):
            logger.warning("Removed %d unknown source citation(s)", len(draft.used_sources) - len(cited))
        return CustomerResponse(
            **draft.model_dump(exclude={"used_sources", "reply", "next_steps"}),
            reply=clean(draft.reply),
            next_steps=[step for step in map(clean, draft.next_steps) if step],
            used_sources=cited,
            model=result.meta.model,
            latency_ms=result.meta.latency_ms,
        )
