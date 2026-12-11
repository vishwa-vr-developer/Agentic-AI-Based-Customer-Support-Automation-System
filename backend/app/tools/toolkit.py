"""All tools wired to one session factory and one set of business rules."""

from __future__ import annotations

from dataclasses import dataclass

from app.core.business_rules import BusinessRules, get_business_rules
from app.database.session import get_session_factory
from app.tools.approval_tools import ApprovalTools
from app.tools.base import SessionFactory
from app.tools.conversation_tools import ConversationTools
from app.tools.customer_tools import CustomerTools
from app.tools.order_tools import OrderTools
from app.tools.payment_tools import PaymentTools
from app.tools.refund_tools import RefundTools
from app.tools.ticket_tools import TicketTools


@dataclass
class SupportTools:
    customers: CustomerTools
    orders: OrderTools
    payments: PaymentTools
    refunds: RefundTools
    tickets: TicketTools
    approvals: ApprovalTools
    conversations: ConversationTools

    @classmethod
    def create(
        cls,
        session_factory: SessionFactory | None = None,
        rules: BusinessRules | None = None,
        *,
        include_ids: bool = False,
    ) -> SupportTools:
        """Opens no connection until a tool is called."""
        factory = session_factory or (lambda: get_session_factory()())
        rules = rules or get_business_rules()
        return cls(*(
            tool(factory, rules, include_ids=include_ids)
            for tool in (CustomerTools, OrderTools, PaymentTools, RefundTools, TicketTools,
                         ApprovalTools, ConversationTools)
        ))
