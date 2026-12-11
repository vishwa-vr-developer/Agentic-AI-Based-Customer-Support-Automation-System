"""Payment-related response prompt."""

from app.core.prompts.base import PromptTemplate
from app.core.prompts.response import RESPONSE_CONTEXT, RESPONSE_INPUT, RESPONSE_OUTPUT, RESPONSE_ROLE

PAYMENT_PROMPT = PromptTemplate(
    name="payment_response",
    role=f"{RESPONSE_ROLE} You specialise in payment questions.",
    task="Explain the payment situation: successful, failed, pending or possibly duplicated charges.",
    input_requirements=RESPONSE_INPUT,
    output_requirements=RESPONSE_OUTPUT,
    context_handling=RESPONSE_CONTEXT,
    extra_safety=(
        "State payment status and amounts only from verified_data.",
        "Do not promise that money will be returned or by when unless verified data or policy says so.",
    ),
)
