"""Which pages each role gets. The backend enforces the same roles on every request."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import streamlit as st

from utils.constants import ADMIN, CUSTOMER, SUPPORT_AGENT
from views import (
    admin_dashboard,
    agent_dashboard,
    approvals,
    chat,
    customer_dashboard,
    knowledge_base,
    my_tickets,
    orders,
    payments,
    refunds,
    settings,
    ticket_management,
)


@dataclass(frozen=True)
class Entry:
    key: str  # URL path
    title: str
    icon: str
    render: Callable[[], None]


_SETTINGS = Entry("settings", "Settings", ":material/settings:", settings.render)
_SUPPORT = (
    Entry("support-dashboard", "Support Dashboard", ":material/dashboard:", agent_dashboard.render),
    Entry("ticket-management", "Ticket Management", ":material/confirmation_number:",
          ticket_management.render),
    Entry("approvals", "Human Approvals", ":material/approval:", approvals.render),
    Entry("knowledge-base", "Knowledge Base", ":material/menu_book:", knowledge_base.render),
)

PAGES: dict[str, tuple[Entry, ...]] = {
    CUSTOMER: (
        Entry("dashboard", "Dashboard", ":material/dashboard:", customer_dashboard.render),
        Entry("chat", "AI Support Chat", ":material/chat:", chat.render),
        Entry("orders", "My Orders", ":material/package_2:", orders.render),
        Entry("payments", "My Payments", ":material/payments:", payments.render),
        Entry("refunds", "My Refunds", ":material/currency_exchange:", refunds.render),
        Entry("tickets", "My Support Tickets", ":material/confirmation_number:", my_tickets.render),
        _SETTINGS,
    ),
    SUPPORT_AGENT: (*_SUPPORT, _SETTINGS),
    ADMIN: (
        Entry("admin", "Admin Dashboard", ":material/monitoring:", admin_dashboard.render),
        *_SUPPORT,
        _SETTINGS,
    ),
}


def build(role: str) -> dict[str, "st.Page"]:
    """The role's pages; the first one is the landing page. Empty for an unknown role."""
    return {
        entry.key: st.Page(entry.render, title=entry.title, icon=entry.icon, url_path=entry.key,
                           default=index == 0)
        for index, entry in enumerate(PAGES.get(role, ()))
    }
