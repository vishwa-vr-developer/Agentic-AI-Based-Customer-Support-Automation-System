"""One chat turn for an authenticated customer. The conversation itself is run by the
LangGraph workflow through :class:`AgentService`; nothing here generates text."""

from __future__ import annotations

import uuid
from typing import Any

from app.core.authorization import Actor
from app.schemas.agents import ResponseStatus
from app.services.agent_service import AgentService
from app.tools.toolkit import SupportTools

_STATUS = {
    ResponseStatus.ANSWERED: "completed",
    ResponseStatus.CLARIFICATION_NEEDED: "needs_clarification",
    ResponseStatus.ESCALATED: "escalated",
    ResponseStatus.AWAITING_HUMAN_REVIEW: "awaiting_approval",
    ResponseStatus.REVIEW_COMPLETED: "completed",
    ResponseStatus.FAILED: "failed",
}


def handle_message(
    agents: AgentService,
    tools: SupportTools,
    actor: Actor,
    message: str,
    conversation_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """``actor`` must be the customer taken from the access token.

    Raises:
        RecordNotFoundError: the conversation is missing, archived or someone else's.
    """
    if conversation_id is None:
        conversation_id = uuid.uuid4()  # the record is created with the first message
    else:
        tools.conversations.get(actor, conversation_id).unwrap()
    response = agents.process_customer_message(
        conversation_id=conversation_id, customer_id=actor.customer_id, message=message
    )
    ticket_id = None
    if response.ticket_number:
        found = tools.tickets.find(actor, ticket_number=response.ticket_number)
        ticket_id = found.data["ticket_id"] if found.ok else None
    return {
        "conversation_id": conversation_id,
        "message": response.response,
        "status": _STATUS[response.status],
        "requires_human_approval": response.awaiting_human_review,
        "ticket_id": ticket_id,
        "ticket_number": response.ticket_number,
        "sources": response.sources,
        "next_steps": response.next_steps,
    }
