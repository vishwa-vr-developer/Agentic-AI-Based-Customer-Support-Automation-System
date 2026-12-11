from __future__ import annotations

import streamlit as st

from auth import session
from components import feedback, layout, tables
from utils import data
from utils.constants import STAFF, TICKET_FINISHED
from utils.format import label, when

LIMIT = 500


def render() -> None:
    user = session.require(*STAFF)
    layout.header("Support Dashboard", "Current workload")
    api = session.api()
    loaded = feedback.load(lambda: data.cached(("agent_dashboard",), lambda: (
        data.fetch_all(api.tickets, limit=LIMIT),
        api.pending_approvals(page_size=1).data["total"],
    )))
    if loaded is None:
        return
    (tickets, total), approvals = loaded
    open_tickets = [t for t in tickets if t["status"] not in TICKET_FINISHED]
    layout.stats([
        ("Assigned to me", sum(t["assigned_agent_id"] == user["user_id"] for t in open_tickets),
         "Open tickets assigned to you"),
        ("Assigned tickets", sum(bool(t["assigned_agent_id"]) for t in open_tickets),
         "Open tickets assigned to anyone"),
        ("Open tickets", len(open_tickets), "Not yet resolved or closed"),
        ("Escalated", sum(t["status"] == "ESCALATED" for t in open_tickets), None),
        ("High priority", sum(t["priority"] == "HIGH" for t in open_tickets), "Open tickets"),
        ("Urgent", sum(t["priority"] == "URGENT" for t in open_tickets), "Open tickets"),
        ("Pending approvals", approvals, None),
    ])
    if total > len(tickets):
        st.caption(f"Ticket figures cover the newest {len(tickets)} of {total} tickets.")

    st.subheader("Recently changed tickets")
    if not tickets:
        layout.empty("There are no tickets yet.")
        return
    recent = sorted(tickets, key=lambda t: t["updated_at"] or "", reverse=True)[:10]
    tables.table([
        {"Ticket": t["ticket_number"], "Subject": t["subject"], "Priority": label(t["priority"]),
         "Status": label(t["status"]), "Last changed": when(t["updated_at"])}
        for t in recent
    ], status_columns=["Priority", "Status"])
    if st.button("Open ticket management", icon=":material/confirmation_number:"):
        layout.go("ticket-management")
