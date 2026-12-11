"""Compiles the customer-support StateGraph."""

from __future__ import annotations

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.agents.base import AgentDependencies
from app.workflows.edges import add_edges
from app.workflows.nodes import build_nodes
from app.workflows.state import SupportState


def build_graph(
    deps: AgentDependencies, checkpointer: BaseCheckpointSaver | None
) -> CompiledStateGraph:
    """Build and compile the graph.

    A checkpointer is required for conversation memory and human-review interrupts;
    the application passes the PostgreSQL one (see ``checkpointing.py``).
    """
    graph = StateGraph(SupportState)
    for name, node in build_nodes(deps).items():
        graph.add_node(name, node)
    add_edges(graph)
    return graph.compile(checkpointer=checkpointer)
