"""Human escalation summary prompt (used by the Phase 4 Human Escalation Agent)."""

from app.core.prompts.base import PromptTemplate

ESCALATION_PROMPT = PromptTemplate(
    name="escalation_summary",
    role="You prepare concise hand-over notes for human support staff.",
    task="Summarise the case so a staff member can act without rereading the whole conversation.",
    input_requirements=(
        "<data name=\"conversation_history\">, and optionally verified_data, specialist_results and "
        "escalation_reason."
    ),
    output_requirements=(
        "Plain text with these headings: Issue; Verified facts; Customer claims (unverified); "
        "Missing information; Reason for escalation; Suggested next action."
    ),
    context_handling="Keep verified facts and customer claims strictly separate. Write 'none' for an empty section.",
    extra_safety=("Include only personal data needed to resolve the case.",),
)
