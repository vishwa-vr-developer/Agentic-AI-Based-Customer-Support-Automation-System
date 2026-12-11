"""Support tickets: creation, updates, history, authorization and escalation."""

from __future__ import annotations

import uuid

import pytest

from app.core.authorization import Actor
from app.models import AuditLog, EscalationRequest, SupportTicket, TicketPriority, TicketStatus
from app.tools.base import ToolStatus
from tests.fixtures.business_fakes import Shop


def new_ticket(shop: Shop, actor: Actor | None = None, **fields) -> str:
    fields.setdefault("category", "ORDER")
    result = shop.tools.tickets.create_ticket(
        actor or shop.me, customer_id=shop.customer.id, subject="Late parcel",
        description="It has not arrived", **fields,
    )
    assert result.ok, result.message
    return result.data["ticket_number"]


def stored(shop: Shop, number: str) -> SupportTicket:
    return shop.query(SupportTicket, ticket_number=number)[0]


def history(shop: Shop, actor: Actor, number: str) -> list[dict]:
    return shop.tools.tickets.get_history(actor, number).data["history"]


def test_creation_uses_configured_priority(shop: Shop):
    number = new_ticket(shop, category="payment", priority=TicketPriority.URGENT)
    ticket = stored(shop, number)
    # A customer cannot choose the priority; the category rule applies.
    assert ticket.priority is TicketPriority.HIGH and ticket.category == "PAYMENT"
    assert ticket.status is TicketStatus.OPEN
    assert stored(shop, new_ticket(shop, shop.staff, priority="URGENT")).priority is TicketPriority.URGENT


def test_card_numbers_never_reach_a_ticket(shop: Shop):
    number = new_ticket(shop)
    shop.tools.tickets.add_message(shop.me, number, "my card is 4111 1111 1111 1111")
    assert "4111" not in str(history(shop, shop.staff, number))


def test_retrieval_and_ownership(shop: Shop):
    number = new_ticket(shop)
    tickets = shop.tools.tickets
    assert tickets.get_ticket(shop.me, number).data["status"] == "OPEN"
    assert [t["ticket_number"] for t in tickets.list_tickets(shop.me, shop.customer.id).data] == [number]
    for result in (
        tickets.get_ticket(shop.stranger, number),
        tickets.get_history(shop.stranger, number),
        tickets.add_message(shop.stranger, number, "hello"),
        tickets.escalate(shop.stranger, number, "please"),
    ):
        assert result.status is ToolStatus.NOT_FOUND
    assert tickets.list_tickets(shop.stranger, shop.customer.id).status is ToolStatus.DENIED
    assert tickets.create_ticket(
        shop.stranger, customer_id=shop.customer.id, subject="s", description="d"
    ).status is ToolStatus.DENIED


def test_customers_cannot_modify_tickets(shop: Shop):
    number = new_ticket(shop)
    tickets = shop.tools.tickets
    for result in (
        tickets.update_status(shop.me, number, "RESOLVED"),
        tickets.update_priority(shop.me, number, "URGENT"),
        tickets.assign(shop.me, number),
        tickets.add_internal_note(shop.me, number, "note"),
    ):
        assert result.status is ToolStatus.DENIED
    assert stored(shop, number).status is TicketStatus.OPEN


def test_staff_updates_are_recorded_with_the_person_who_made_them(shop: Shop):
    number = new_ticket(shop)
    tickets = shop.tools.tickets
    assert tickets.assign(shop.staff, number, shop.agent.id).ok
    assert tickets.update_priority(shop.staff, number, "URGENT").ok
    assert tickets.update_status(shop.staff, number, "WAITING_FOR_CUSTOMER").ok
    assert tickets.add_internal_note(shop.staff, number, "suspected courier fault").ok
    assert tickets.add_message(shop.staff, number, "Which address should we use?").ok
    assert tickets.add_message(shop.me, number, "The usual one").ok
    assert stored(shop, number).status is TicketStatus.IN_PROGRESS  # the reply reopened the work
    assert tickets.update_status(shop.staff, number, "RESOLVED", note="delivered").ok
    assert stored(shop, number).resolved_at is not None

    full = history(shop, shop.staff, number)
    assert [e["type"] for e in full][:4] == ["CREATED", "ASSIGNED", "PRIORITY_CHANGED", "STATUS_CHANGED"]
    assert all(e["actor_user_id"] == str(shop.agent.id) for e in full if e["by"] == "SUPPORT_AGENT")
    visible = history(shop, shop.me, number)
    text = str(visible)
    assert "Which address" in text and "usual one" in text
    assert "courier fault" not in text and "delivered" not in text
    assert {e["type"] for e in visible} == {"CREATED", "STATUS_CHANGED", "STAFF_REPLY", "CUSTOMER_MESSAGE"}
    assert shop.query(AuditLog, action="ticket.status_changed")


def test_invalid_transitions_and_assignments(shop: Shop):
    number = new_ticket(shop)
    tickets = shop.tools.tickets
    assert tickets.update_status(shop.staff, number, "CLOSED").ok
    assert tickets.update_status(shop.staff, number, "OPEN").status is ToolStatus.CONFLICT
    assert tickets.add_message(shop.me, number, "again").status is ToolStatus.CONFLICT
    assert tickets.update_priority(shop.staff, number, "LOW").status is ToolStatus.CONFLICT
    other = new_ticket(shop)
    assert tickets.assign(shop.staff, other, shop.customer.user_id).status is ToolStatus.INVALID_INPUT
    assert tickets.assign(shop.staff, other, uuid.uuid4()).status is ToolStatus.INVALID_INPUT
    assert tickets.update_status(shop.staff, other, "NONSENSE").status is ToolStatus.INVALID_INPUT


def test_automatic_assignment_picks_an_active_support_agent(shop: Shop):
    assigned = shop.tools.tickets.assign(shop.staff, new_ticket(shop))
    assert assigned.ok and assigned.data["assigned_agent_id"]


def test_escalation_of_a_ticket(shop: Shop):
    number = new_ticket(shop)
    first = shop.tools.tickets.escalate(shop.me, number, "Still nothing after a week")
    assert first.ok and "reason" not in first.data
    ticket = stored(shop, number)
    assert ticket.status is TicketStatus.ESCALATED and ticket.priority is TicketPriority.HIGH
    again = shop.tools.tickets.escalate(shop.me, number, "Hello?")
    assert again.data["escalation_id"] == first.data["escalation_id"]
    for view in (first.data, again.data):  # internal handling details stay internal
        assert not {"reason", "context", "decision_notes", "decided_by_id"} & set(view)
    asked = [e for e in history(shop, shop.staff, number) if e["type"] == "ESCALATED"]
    assert [e["by"] for e in asked] == ["CUSTOMER"]
    assert len(shop.query(EscalationRequest, ticket_id=ticket.id)) == 1


def case(shop: Shop, **fields) -> dict:
    return {
        "customer_id": shop.customer.id, "idempotency_key": "conv:turn", "reason": "Needs a person",
        "priority": "HIGH", "customer_message": "Help", "summary": "internal summary", **fields,
    }


def test_open_case_is_idempotent(shop: Shop):
    first = shop.tools.approvals.open_case(case(shop))
    second = shop.tools.approvals.open_case(case(shop))
    assert first.ok and second.data["ticket_number"] == first.data["ticket_number"]
    assert len(shop.query(SupportTicket)) == 1
    assert "internal summary" not in str(history(shop, shop.me, first.data["ticket_number"]))
    stolen = shop.tools.approvals.open_case(case(shop, customer_id=shop.other.id))
    assert stolen.status is ToolStatus.DENIED


@pytest.mark.parametrize(("approved", "ticket_status"), [(True, "IN_PROGRESS"), (False, "RESOLVED")])
def test_decisions_are_recorded_once_by_real_staff(shop: Shop, approved, ticket_status):
    opened = shop.tools.approvals.open_case(case(shop, requires_approval=True)).data
    assert [p["escalation_id"] for p in shop.tools.approvals.list_pending(shop.staff).data] \
        == [opened["escalation_id"]]
    assert shop.tools.approvals.list_pending(shop.me).status is ToolStatus.DENIED

    def decide(reviewer, value=approved):
        return shop.tools.approvals.decide(
            shop.staff, escalation_id=opened["escalation_id"], reviewer_id=reviewer,
            approved=value, notes="checked the photos",
        )

    assert decide(shop.customer.user_id).status is ToolStatus.DENIED
    assert decide(uuid.uuid4()).status is ToolStatus.DENIED
    done = decide(shop.agent.id)
    assert done.data["status"] == ("APPROVED" if approved else "REJECTED")
    assert done.data["decided_by_id"] == str(shop.agent.id) and done.data["decided_at"]
    assert done.data["decision_notes"] == "checked the photos"
    assert decide(shop.agent.id).ok  # repeating the same decision changes nothing
    assert decide(shop.agent.id, not approved).status is ToolStatus.CONFLICT
    assert stored(shop, opened["ticket_number"]).status.value == ticket_status


def test_a_plain_escalation_cannot_be_approved(shop: Shop):
    opened = shop.tools.approvals.open_case(case(shop)).data
    result = shop.tools.approvals.decide(
        shop.staff, escalation_id=opened["escalation_id"], reviewer_id=shop.agent.id, approved=True
    )
    assert result.status is ToolStatus.CONFLICT
