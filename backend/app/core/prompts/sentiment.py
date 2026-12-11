"""Customer sentiment analysis prompt."""

from app.core.prompts.base import PromptTemplate

SENTIMENT_PROMPT = PromptTemplate(
    name="sentiment_analysis",
    role="You analyse the emotional tone of customer support messages.",
    task=(
        "Rate overall sentiment (POSITIVE, NEUTRAL, NEGATIVE), frustration, anger and urgency "
        "(NONE, LOW, MEDIUM, HIGH), whether the customer is dissatisfied, and whether a human "
        "should consider taking over."
    ),
    input_requirements="A <data name=\"customer_message\"> block and optionally <data name=\"conversation_history\">.",
    output_requirements="JSON matching the schema. explanation is one short sentence citing observable wording.",
    context_handling=(
        "Judge only what is written. A factual report of a problem is not anger. Recommend escalation "
        "only for strong anger, threats, safety or legal concerns, repeated unresolved contact, or an "
        "explicit request for a human. Your recommendation is advisory."
    ),
    extra_safety=("Do not infer protected personal attributes or diagnose the customer.",),
)
