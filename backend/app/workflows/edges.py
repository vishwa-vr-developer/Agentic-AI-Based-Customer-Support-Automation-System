"""Graph wiring: normal and conditional edges."""

from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from app.schemas.agents import AgentName, Route
from app.workflows.routing import route_after_escalation, route_from_supervisor

SPECIALISTS = (
    AgentName.CUSTOMER, AgentName.ORDER, AgentName.PAYMENT, AgentName.REFUND, AgentName.KNOWLEDGE
)


def add_edges(graph: StateGraph) -> None:
    graph.add_edge(START, AgentName.CLASSIFICATION.value)
    graph.add_edge(AgentName.CLASSIFICATION.value, AgentName.SENTIMENT.value)
    graph.add_edge(AgentName.SENTIMENT.value, AgentName.SUPERVISOR.value)

    graph.add_conditional_edges(
        AgentName.SUPERVISOR.value,
        route_from_supervisor,
        {route.value: route.value for route in Route},
    )
    for specialist in SPECIALISTS:
        graph.add_edge(specialist.value, AgentName.SUPERVISOR.value)  # supervisor evaluation

    graph.add_conditional_edges(
        AgentName.ESCALATION.value,
        route_after_escalation,
        {
            AgentName.HUMAN_REVIEW.value: AgentName.HUMAN_REVIEW.value,
            AgentName.RESPONSE.value: AgentName.RESPONSE.value,
        },
    )
    graph.add_edge(AgentName.HUMAN_REVIEW.value, AgentName.RESPONSE.value)
    graph.add_edge(AgentName.RESPONSE.value, END)
