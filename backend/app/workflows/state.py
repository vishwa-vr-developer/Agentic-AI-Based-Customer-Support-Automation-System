"""Shared LangGraph state.

Two lifetimes share one checkpointed state per conversation thread:

* conversation-level: ``conversation_history``, ``execution_trace``, ``clarification_count``,
  ``failed_turns``, ``unanswered_turns`` - preserved across turns;
* turn-level: everything else - reset by :func:`new_turn` for each customer message, so
  stale order/payment data or routing decisions never leak into a later turn.

All values are JSON-serialisable (identifiers are strings, models are dicts).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Annotated, Any, TypedDict

HISTORY_CAP = 100
TRACE_CAP = 300


def resettable_list(cap: int | None = None) -> Callable[[list, list | None], list]:
    """Reducer: append updates; an explicit ``None`` clears the list."""

    def reducer(current: list | None, update: list | None) -> list:
        if update is None:
            return []
        merged = [*(current or []), *update]
        return merged[-cap:] if cap else merged

    return reducer


def append_capped(cap: int) -> Callable[[list, list], list]:
    def reducer(current: list | None, update: list | None) -> list:
        return [*(current or []), *(update or [])][-cap:]

    return reducer


class SupportState(TypedDict, total=False):
    # identity (set by the server, never by agents)
    conversation_id: str
    customer_id: str
    turn_id: str

    # conversation-level
    conversation_history: Annotated[list[dict[str, str]], append_capped(HISTORY_CAP)]
    execution_trace: Annotated[list[dict[str, Any]], append_capped(TRACE_CAP)]
    clarification_count: int
    failed_turns: int
    unanswered_turns: int  # consecutive knowledge questions without an answer

    # current message
    user_message: str

    # classification
    model_unavailable: bool  # the provider failed: later steps do not call it again this turn
    classified_intent: str | None
    classification_confidence: float | None
    extracted_entities: dict[str, Any]
    missing_information: list[str]

    # sentiment (model estimates, not facts)
    customer_sentiment: str | None
    frustration_level: str | None
    anger_level: str | None
    urgency_level: str | None
    sentiment_recommends_escalation: bool

    # supervision
    supervisor_decision: dict[str, Any] | None
    selected_agent: str | None
    pending_agents: list[str]
    supervisor_steps: int
    escalation_required: bool
    escalation_reason: str | None
    escalation: dict[str, Any] | None

    # verified backend data (supplied by trusted code only)
    order_context: dict[str, Any] | None
    payment_context: dict[str, Any] | None
    refund_context: dict[str, Any] | None

    # knowledge / RAG
    knowledge_context: dict[str, Any] | None
    retrieved_documents: list[dict[str, Any]]

    # results
    agent_results: Annotated[list[dict[str, Any]], resettable_list()]
    error_messages: Annotated[list[dict[str, str]], resettable_list()]
    generated_response: str | None
    response_status: str | None
    response_sources: list[str]
    next_steps: list[str]

    # human in the loop
    requires_human_approval: bool
    human_review_status: str
    human_review: dict[str, Any] | None


def new_turn(
    *,
    conversation_id: uuid.UUID,
    customer_id: uuid.UUID,
    message: str,
    order_context: dict[str, Any] | None = None,
    payment_context: dict[str, Any] | None = None,
    refund_context: dict[str, Any] | None = None,
    retrieved_documents: list[dict[str, Any]] | None = None,
) -> SupportState:
    """Graph input for a new customer message: adds it to history and resets turn fields."""
    return SupportState(
        conversation_id=str(conversation_id),
        customer_id=str(customer_id),
        turn_id=uuid.uuid4().hex,
        user_message=message,
        conversation_history=[{"role": "customer", "content": message}],
        model_unavailable=False,
        classified_intent=None,
        classification_confidence=None,
        extracted_entities={},
        missing_information=[],
        customer_sentiment=None,
        frustration_level=None,
        anger_level=None,
        urgency_level=None,
        sentiment_recommends_escalation=False,
        supervisor_decision=None,
        selected_agent=None,
        pending_agents=[],
        supervisor_steps=0,
        escalation_required=False,
        escalation_reason=None,
        escalation=None,
        order_context=order_context,
        payment_context=payment_context,
        refund_context=refund_context,
        knowledge_context=None,
        retrieved_documents=retrieved_documents or [],
        agent_results=None,  # type: ignore[typeddict-item]  # None clears the list
        error_messages=None,  # type: ignore[typeddict-item]
        generated_response=None,
        response_status=None,
        response_sources=[],
        next_steps=[],
        requires_human_approval=False,
        human_review_status="NOT_REQUIRED",
        human_review=None,
    )
