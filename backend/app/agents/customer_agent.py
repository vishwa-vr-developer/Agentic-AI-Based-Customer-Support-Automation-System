"""Customer Agent: the customer's own profile, account status, orders and tickets.

Read-only, and limited to the customer of the conversation. It runs only when the
Supervisor sees a question about the customer's own records.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from app.agents.base import (
    LOOKUP_SUMMARIES,
    AgentDependencies,
    ToolCalls,
    customer_actor,
    entity,
    lookup_status,
    result_update,
)
from app.schemas.agents import (
    AgentName,
    AgentResult,
    CustomerLookupRequest,
    CustomerOperation,
    ResultStatus,
)
from app.workflows.state import SupportState


def _operation(message: str, ticket_number: str | None) -> CustomerOperation:
    text = message.lower()
    if ticket_number:
        return CustomerOperation.TICKET_STATUS
    if re.search(r"\b(tickets?|support requests?|complaints?)\b", text):
        return CustomerOperation.TICKET_HISTORY
    if re.search(r"\borders?\b", text):
        return CustomerOperation.ORDER_HISTORY
    return CustomerOperation.ACCOUNT


class CustomerAgent:
    name = AgentName.CUSTOMER

    def __init__(self, deps: AgentDependencies) -> None:
        self.deps = deps

    def __call__(self, state: SupportState) -> dict[str, Any]:
        ticket_number = entity(state, "ticket_number")
        request = CustomerLookupRequest(
            customer_id=uuid.UUID(state["customer_id"]),
            operation=_operation(state["user_message"], ticket_number),
            ticket_number=ticket_number,
        )
        details: dict[str, Any] = {"lookup_request": request.model_dump(mode="json")}
        calls = ToolCalls(self.name)
        if self.deps.tools is None:
            result = AgentResult(
                agent=self.name, status=ResultStatus.LOOKUP_PENDING, details=details,
                summary="Account records have not been looked up.",
            )
        else:
            result = self._look_up(state, request, details, calls)
        return {**result_update(result), "error_messages": calls.errors, "tool_log": calls.log}

    def _look_up(
        self, state: SupportState, request: CustomerLookupRequest, details: dict[str, Any], calls: ToolCalls
    ) -> AgentResult:
        actor, tools = customer_actor(state), self.deps.tools
        customers, me = tools.customers, request.customer_id
        if request.operation is CustomerOperation.TICKET_STATUS:
            key, found = "tickets", calls.add(tools.tickets.get_history(actor, request.ticket_number))
        elif request.operation is CustomerOperation.TICKET_HISTORY:
            key, found = "tickets", calls.add(customers.get_ticket_history(actor, me, limit=5))
        elif request.operation is CustomerOperation.ORDER_HISTORY:
            key, found = "orders", calls.add(customers.get_order_history(actor, me, limit=5))
        else:
            key, found = "customer", calls.add(customers.get_profile(actor, me))
            if found.ok:
                account = calls.add(customers.get_account_status(actor, me))
                if account.ok:
                    found.data.update(account.data)
                    details["high_risk"] = not account.data["account_active"]
                else:
                    found = account

        status = lookup_status(found)
        summary = LOOKUP_SUMMARIES.get(status, "")
        if found.ok:
            details[key] = found.data
            summary = (
                "The customer's records were read from the database."
                if found.data
                else "No records of this kind exist for this customer."
            )
        return AgentResult(
            agent=self.name, status=status, summary=summary,
            verified=status is ResultStatus.DATA_AVAILABLE, details=details,
        )
