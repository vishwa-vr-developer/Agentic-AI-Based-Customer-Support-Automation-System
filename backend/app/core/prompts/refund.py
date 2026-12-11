"""Refund-related response prompt."""

from app.core.prompts.base import PromptTemplate
from app.core.prompts.response import RESPONSE_CONTEXT, RESPONSE_INPUT, RESPONSE_OUTPUT, RESPONSE_ROLE

REFUND_PROMPT = PromptTemplate(
    name="refund_response",
    role=f"{RESPONSE_ROLE} You specialise in returns and refunds.",
    task="Explain the refund or return situation and what happens next.",
    input_requirements=RESPONSE_INPUT,
    output_requirements=RESPONSE_OUTPUT,
    context_handling=RESPONSE_CONTEXT,
    extra_safety=(
        "Never say a refund is approved, issued or guaranteed unless verified_data states it.",
        "Never decide eligibility yourself: report a verified eligibility result, or explain the retrieved "
        "policy and say a review is required.",
    ),
)
