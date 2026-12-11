from __future__ import annotations

from typing import Any

import streamlit as st

from api.endpoints import SupportApi
from auth import session
from components import feedback, layout, tables
from utils import data
from utils.constants import CUSTOMER, ORDER_PENDING_STATUSES, REFUND_PENDING_STATUSES, TICKET_FINISHED
from utils.format import day, escape, label, money


def _load(api: SupportApi) -> dict[str, Any]:
    orders, order_total = data.fetch_all(api.my_orders)
    tickets, _ = data.fetch_all(api.my_tickets)
    return {
        "profile": api.my_profile().data,
        "orders": orders,
        "order_total": order_total,
        "open_tickets": sum(t["status"] not in TICKET_FINISHED for t in tickets),
        "pending_refunds": sum(
            api.refunds(status=status, page_size=1).data["total"] for status in REFUND_PENDING_STATUSES
        ),
        "conversations": api.conversations(page_size=5).data["items"],
    }


def render() -> None:
    user = session.require(CUSTOMER)
    layout.header(f"Welcome, {user['full_name'].split()[0]}", "Your support overview")
    api = session.api()
    overview = feedback.load(lambda: data.cached(("dashboard",), lambda: _load(api)))
    if overview is None:
        return

    orders = overview["orders"]
    layout.stats([
        ("Total orders", overview["order_total"], None),
        ("Pending orders", sum(o["status"] in ORDER_PENDING_STATUSES for o in orders),
         "Not yet delivered, cancelled or returned"),
        ("Open support tickets", overview["open_tickets"], "Not yet resolved or closed"),
        ("Pending refunds", overview["pending_refunds"], "Waiting for a decision"),
    ])

    left, right = st.columns([3, 2])
    with left:
        st.subheader("Recent orders")
        if orders:
            tables.table([
                {"Order ID": o["order_number"], "Date": day(o["ordered_at"]),
                 "Status": label(o["status"]), "Total": money(o["total_amount"], o["currency"])}
                for o in orders[:5]
            ], status_columns=["Status"])
        else:
            layout.empty("You have no orders yet.")

        st.subheader("Recent conversations")
        if not overview["conversations"]:
            layout.empty("No conversations yet. Open AI Support Chat to ask a question.", ":material/chat:")
        for conversation in overview["conversations"]:
            with st.container(border=True):
                text, button = st.columns([4, 1], vertical_alignment="center")
                text.markdown(
                    f"{escape(conversation['title'] or 'Conversation')}  \n"
                    f":gray[{escape(day(conversation['created_at']))}] {layout.badge(conversation['status'])}"
                )
                if button.button("Open", key=f"open_{conversation['conversation_id']}", width="stretch"):
                    st.session_state["chat_conversation"] = conversation["conversation_id"]
                    layout.go("chat")

    with right:
        st.subheader("Your profile")
        profile = overview["profile"]
        with st.container(border=True):
            layout.details([
                ("Name", profile["full_name"]),
                ("Email", profile["email"]),
                ("Phone", profile["phone"] or "Not available"),
                ("City", profile["city"] or "Not available"),
                ("Customer since", day(profile["member_since"])),
            ])
