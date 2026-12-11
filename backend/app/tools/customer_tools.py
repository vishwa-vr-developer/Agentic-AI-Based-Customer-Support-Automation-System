"""Customer Agent tools."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.authorization import Actor, customer_scope
from app.core.exceptions import AuthorizationError, RecordNotFoundError
from app.models import Customer
from app.repositories import customer_repository, order_repository, ticket_repository
from app.tools import inputs, views
from app.tools.base import ToolBase, ToolResult


class CustomerTools(ToolBase):
    def _customer(self, session: Session, actor: Actor, customer_id: uuid.UUID) -> Customer:
        customer_scope(session, actor, customer_id)
        customer = customer_repository.get(session, customer_id)
        if customer is None:
            raise RecordNotFoundError("Customer not found")
        return customer

    def get_profile(self, actor: Actor, customer_id: Any) -> ToolResult:
        """Search by customer id / retrieve the profile."""

        def operation(session: Session):
            args = inputs.CustomerRef(customer_id=customer_id)
            return views.customer_view(self._customer(session, actor, args.customer_id), staff=actor.is_staff)

        return self._run("customer.get_profile", actor, operation)

    def find_by_email(self, actor: Actor, email: str) -> ToolResult:
        def operation(session: Session):
            args = inputs.EmailRef(email=email)
            scope = customer_scope(session, actor)
            customer = customer_repository.get_by_email(session, args.email)
            # A customer gets the same refusal for another account and for no account.
            if scope is not None and (customer is None or customer.id != scope):
                raise AuthorizationError("Access to another customer's records is not allowed")
            if customer is None:
                raise RecordNotFoundError("Customer not found")
            return views.customer_view(customer, staff=actor.is_staff)

        return self._run("customer.find_by_email", actor, operation)

    def get_account_status(self, actor: Actor, customer_id: Any) -> ToolResult:
        def operation(session: Session):
            args = inputs.CustomerRef(customer_id=customer_id)
            return views.account_view(self._customer(session, actor, args.customer_id))

        return self._run("customer.get_account_status", actor, operation)

    def get_order_history(self, actor: Actor, customer_id: Any, limit: int = 10) -> ToolResult:
        def operation(session: Session):
            args = inputs.CustomerRef(customer_id=customer_id, limit=limit)
            self._customer(session, actor, args.customer_id)
            orders = order_repository.list_for_customer(session, args.customer_id, limit=args.limit)
            return [views.order_summary(o, ids=self.include_ids) for o in orders]

        return self._run("customer.get_order_history", actor, operation)

    def get_ticket_history(self, actor: Actor, customer_id: Any, limit: int = 10) -> ToolResult:
        def operation(session: Session):
            args = inputs.CustomerRef(customer_id=customer_id, limit=limit)
            self._customer(session, actor, args.customer_id)
            tickets = ticket_repository.list_for_customer(session, args.customer_id, limit=args.limit)
            return [views.ticket_view(t, staff=actor.is_staff, ids=self.include_ids) for t in tickets]

        return self._run("customer.get_ticket_history", actor, operation)
