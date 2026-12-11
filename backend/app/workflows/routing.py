"""Conditional-edge functions. They only translate state into a node name."""

from __future__ import annotations

import logging

from app.schemas.agents import AgentName, ReviewStatus, Route
from app.workflows.state import SupportState

logger = logging.getLogger(__name__)


def route_from_supervisor(state: SupportState) -> str:
    """Node selected by the Supervisor; anything unknown goes to a human, never onward."""
    selected = state.get("selected_agent")
    try:
        return Route(selected).value
    except ValueError:
        logger.error("Routing error: unknown target %r", selected)
        return Route.ESCALATE.value


def route_after_escalation(state: SupportState) -> str:
    """Pause for review when approval is required, otherwise reply right away."""
    if state.get("requires_human_approval") and state.get("human_review_status") == ReviewStatus.PENDING.value:
        return AgentName.HUMAN_REVIEW.value
    return AgentName.RESPONSE.value
