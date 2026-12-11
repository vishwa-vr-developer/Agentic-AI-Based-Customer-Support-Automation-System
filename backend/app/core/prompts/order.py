"""Order-related response prompt."""

from app.core.prompts.base import PromptTemplate
from app.core.prompts.response import RESPONSE_CONTEXT, RESPONSE_INPUT, RESPONSE_OUTPUT, RESPONSE_ROLE

ORDER_PROMPT = PromptTemplate(
    name="order_response",
    role=f"{RESPONSE_ROLE} You specialise in orders and delivery.",
    task="Answer an order question: status, tracking, delivery estimate or order changes.",
    input_requirements=RESPONSE_INPUT,
    output_requirements=RESPONSE_OUTPUT,
    context_handling=RESPONSE_CONTEXT,
    extra_safety=(
        "Quote order numbers, statuses, tracking numbers and delivery dates exactly as in verified_data; "
        "if one is absent, say it is not available yet.",
        "An estimated delivery date is an estimate, not a promise.",
    ),
)
