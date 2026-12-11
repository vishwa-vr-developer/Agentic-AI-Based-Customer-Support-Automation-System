"""Order Management Agent.

Looks up the customer's own orders with the order tools (or uses verified data supplied
by the backend). Without tools nothing is looked up; nothing is ever invented.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from app.agents import rules
from app.agents.base import (
    LOOKUP_SUMMARIES,
    AgentDependencies,
    ToolCalls,
    customer_actor,
    entity,
    lookup_status,
    result_update,
    verified_context,
)
from app.schemas.agents import (
    AgentName,
    AgentResult,
    OrderLookupRequest,
    OrderOperation,
    ResultStatus,
)
from app.workflows.state import SupportState


def _operation(message: str) -> OrderOperation:
    text = message.lower()
    if re.search(r"\b(track|tracking|where)\b", text):
        return OrderOperation.TRACKING
    if re.search(r"\b(when|arrive|arrival|deliver\w*)\b", text):
        return OrderOperation.DELIVERY_ESTIMATE
    if re.search(r"\b(details?|items?|invoice)\b", text):
        return OrderOperation.DETAILS
    return OrderOperation.STATUS


class OrderAgent:
    name = AgentName.ORDER

    def __init__(self, deps: AgentDependencies) -> None:
        self.deps = deps

    def __call__(self, state: SupportState) -> dict[str, Any]:
        data, errors = verified_context(state, "order_context", self.name)
        number = entity(state, "order_number") or (data or {}).get("order_number")
        request = OrderLookupRequest(
            customer_id=uuid.UUID(state["customer_id"]),
            operation=_operation(state["user_message"]),
            order_number=number,
        )
        details: dict[str, Any] = {"lookup_request": request.model_dump(mode="json")}
        calls = ToolCalls(self.name)
        if not data and self.deps.tools:
            result = self._look_up(state, request, details, calls)
        elif data:
            details["order"] = data
            result = AgentResult(agent=self.name, status=ResultStatus.DATA_AVAILABLE, verified=True,
                                 summary="Verified order information is available.", details=details)
        elif number:
            result = AgentResult(
                agent=self.name, status=ResultStatus.LOOKUP_PENDING, details=details,
                summary=f"Order {number} has not been looked up; live order data is not available.",
            )
        else:
            result = AgentResult(
                agent=self.name, status=ResultStatus.NEEDS_INFORMATION, details=details,
                summary="An order number is needed.", missing_information=["order number"],
            )
        return {**result_update(result), "error_messages": errors + calls.errors, "tool_log": calls.log}

    def _look_up(
        self, state: SupportState, request: OrderLookupRequest, details: dict[str, Any], calls: ToolCalls
    ) -> AgentResult:
        actor = customer_actor(state)
        orders = self.deps.tools.orders
        if request.order_number:
            found = calls.add(orders.get_order(
                actor, order_number=request.order_number,
                include_address=bool(rules.ADDRESS_WORDS.search(state["user_message"])),
            ))
            key, summary = "order", "Order information was read from the database."
        else:
            found = calls.add(orders.list_orders(actor, request.customer_id, limit=5))
            key, summary = "orders", "The customer's recent orders were read from the database."
        status = lookup_status(found)
        if found.ok and not found.data:
            status, summary = ResultStatus.NOT_FOUND, "This customer has no orders."
        elif found.ok:
            details[key] = found.data
        return AgentResult(
            agent=self.name, status=status, summary=LOOKUP_SUMMARIES.get(status, summary) if not found.ok else summary,
            verified=status is ResultStatus.DATA_AVAILABLE, details=details,
        )
