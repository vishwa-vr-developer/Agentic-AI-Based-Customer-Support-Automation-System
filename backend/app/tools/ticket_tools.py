"""Support ticket tools, used by the Human Escalation Agent and (later) staff screens."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.core.authorization import Actor, customer_scope
from app.models import ActorType, SupportTicket
from app.repositories import ticket_repository
from app.services import approval_service, ticket_service
from app.tools import inputs, views
from app.tools.base import ToolBase, ToolResult


class TicketTools(ToolBase):
    def _change(
        self, name: str, actor: Actor, build: Callable[[], inputs.TicketRef],
        apply: Callable[[Session, SupportTicket, Any], None],
    ) -> ToolResult:
        def operation(session: Session):
            args = build()
            ticket = ticket_service.get(session, actor, ticket_number=args.ticket_number, for_update=True)
            apply(session, ticket, args)
            return views.ticket_view(ticket, staff=actor.is_staff, ids=self.include_ids)

        return self._run(name, actor, operation)

    def create_ticket(self, actor: Actor, **fields: Any) -> ToolResult:
        """``customer_id``, ``subject``, ``description``, ``category`` and (staff) ``priority``."""

        def operation(session: Session):
            args = inputs.NewTicket(**fields)
            ticket = ticket_service.create(session, actor, self.rules, **args.model_dump())
            return views.ticket_view(ticket, staff=actor.is_staff, ids=self.include_ids)

        return self._run("ticket.create", actor, operation)

    def get_ticket(self, actor: Actor, ticket_number: str) -> ToolResult:
        return self._change(
            "ticket.get", actor, lambda: inputs.TicketRef(ticket_number=ticket_number), lambda *_: None
        )

    def list_tickets(self, actor: Actor, customer_id: Any, limit: int = 10) -> ToolResult:
        def operation(session: Session):
            args = inputs.CustomerRef(customer_id=customer_id, limit=limit)
            customer_scope(session, actor, args.customer_id)
            tickets = ticket_repository.list_for_customer(session, args.customer_id, limit=args.limit)
            return [views.ticket_view(t, staff=actor.is_staff) for t in tickets]

        return self._run("ticket.list", actor, operation)

    def find(self, actor: Actor, *, ticket_id: Any = None, ticket_number: str | None = None) -> ToolResult:
        def operation(session: Session):
            ticket = ticket_service.get(session, actor, ticket_id=ticket_id, ticket_number=ticket_number)
            return views.ticket_view(ticket, staff=actor.is_staff, ids=self.include_ids)

        return self._run("ticket.find", actor, operation)

    def page(self, actor: Actor, **filters: Any) -> ToolResult:
        """Customers get their own tickets; staff all, optionally of one customer."""

        def operation(session: Session):
            args = inputs.TicketPage(**filters)
            tickets, total = ticket_repository.page(
                session, customer_id=customer_scope(session, actor, args.customer_id), status=args.status,
                page=args.page, page_size=args.page_size, newest_first=args.newest_first,
            )
            items = [views.ticket_view(t, staff=actor.is_staff, ids=self.include_ids) for t in tickets]
            return {"items": items, "total": total, "page": args.page, "page_size": args.page_size}

        return self._run("ticket.page", actor, operation)

    def update(self, actor: Actor, ticket_number: str, **changes: Any) -> ToolResult:
        """Staff only: several changes in one transaction (all or nothing)."""

        def apply(session: Session, ticket: SupportTicket, args: inputs.TicketUpdate) -> None:
            if args.assigned_agent_id or args.auto_assign:
                ticket_service.assign(session, actor, ticket, args.assigned_agent_id)
            if args.priority:
                ticket_service.change_priority(session, actor, ticket, args.priority)
            if args.status:
                ticket_service.change_status(session, actor, ticket, args.status, note=args.note)
            elif args.note:
                ticket_service.add_internal_note(session, actor, ticket, args.note)

        return self._change(
            "ticket.update", actor,
            lambda: inputs.TicketUpdate(ticket_number=ticket_number, **changes), apply,
        )

    def update_status(self, actor: Actor, ticket_number: str, status: Any, note: str | None = None) -> ToolResult:
        return self._change(
            "ticket.update_status", actor,
            lambda: inputs.TicketStatusChange(ticket_number=ticket_number, status=status, note=note),
            lambda s, t, a: ticket_service.change_status(s, actor, t, a.status, note=a.note),
        )

    def update_priority(self, actor: Actor, ticket_number: str, priority: Any) -> ToolResult:
        return self._change(
            "ticket.update_priority", actor,
            lambda: inputs.TicketPriorityChange(ticket_number=ticket_number, priority=priority),
            lambda s, t, a: ticket_service.change_priority(s, actor, t, a.priority),
        )

    def assign(self, actor: Actor, ticket_number: str, agent_id: Any = None) -> ToolResult:
        return self._change(
            "ticket.assign", actor,
            lambda: inputs.TicketAssignment(ticket_number=ticket_number, agent_id=agent_id),
            lambda s, t, a: ticket_service.assign(s, actor, t, a.agent_id),
        )

    def add_internal_note(self, actor: Actor, ticket_number: str, body: str) -> ToolResult:
        return self._change(
            "ticket.add_internal_note", actor,
            lambda: inputs.TicketText(ticket_number=ticket_number, body=body),
            lambda s, t, a: ticket_service.add_internal_note(s, actor, t, a.body),
        )

    def add_message(self, actor: Actor, ticket_number: str, body: str) -> ToolResult:
        """A customer-visible message from the customer or from staff."""
        return self._change(
            "ticket.add_message", actor,
            lambda: inputs.TicketText(ticket_number=ticket_number, body=body),
            lambda s, t, a: ticket_service.add_message(s, actor, t, a.body),
        )

    def escalate(self, actor: Actor, ticket_number: str, reason: str, priority: Any = "HIGH") -> ToolResult:
        def operation(session: Session):
            args = inputs.TicketEscalation(ticket_number=ticket_number, reason=reason, priority=priority)
            ticket = ticket_service.get(session, actor, ticket_number=args.ticket_number, for_update=True)
            return self._escalate_existing(session, actor, ticket, args)

        return self._run("ticket.escalate", actor, operation)

    def _escalate_existing(
        self, session: Session, actor: Actor, ticket: SupportTicket, args: inputs.TicketEscalation
    ) -> dict[str, Any]:
        escalation = next(
            (e for e in ticket.escalation_requests
             if e.escalation_status in ticket_repository.OPEN_ESCALATIONS),
            None,  # an open one means it is already with staff
        ) or approval_service.escalate_ticket(session, actor, ticket, args.reason, args.priority)
        return views.escalation_view(escalation, ticket, staff=actor.type is not ActorType.CUSTOMER)

    def get_history(self, actor: Actor, ticket_number: str) -> ToolResult:
        """Customers see only customer-visible entries."""

        def operation(session: Session):
            args = inputs.TicketRef(ticket_number=ticket_number)
            ticket = ticket_service.get(session, actor, ticket_number=args.ticket_number)
            events = ticket_repository.events(session, ticket.id, include_internal=actor.is_staff)
            return {
                "ticket": views.ticket_view(ticket, staff=actor.is_staff, ids=self.include_ids),
                "history": [views.event_view(e, staff=actor.is_staff) for e in events],
            }

        return self._run("ticket.get_history", actor, operation)
