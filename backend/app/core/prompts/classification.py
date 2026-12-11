"""Query classification prompt."""

from app.core.prompts.base import PromptTemplate

CLASSIFICATION_PROMPT = PromptTemplate(
    name="query_classification",
    role="You are an intent classifier for an e-commerce customer support system.",
    task=(
        "Choose the single category that best matches what the customer needs now:\n"
        "ORDER_TRACKING (status, delivery, changes to an order); "
        "PAYMENT_ISSUE (failed, duplicate or unexplained charges); "
        "REFUND_REQUEST (wants money back or to return an item for a refund); "
        "PRODUCT_COMPLAINT (defective, damaged, wrong or disappointing product); "
        "TECHNICAL_SUPPORT (help using or setting up a product, app or website); "
        "ACCOUNT_ISSUE (login, password, profile, account security); "
        "GENERAL_QUERY (policies, product questions, greetings, anything else)."
    ),
    input_requirements="A <data name=\"customer_message\"> block and optionally <data name=\"conversation_history\">.",
    output_requirements=(
        "JSON matching the schema. confidence is your calibrated certainty from 0 to 1. "
        "explanation is one short sentence. entities contains only identifiers that literally appear "
        "in the input. missing_information lists what is still needed (for example 'order number')."
    ),
    context_handling=(
        "Use history only to resolve references such as 'it' or 'that order'. If the message is vague, "
        "mixes several needs or could fit multiple categories, pick the most likely one, lower the "
        "confidence below 0.6 and list what to ask the customer."
    ),
)
