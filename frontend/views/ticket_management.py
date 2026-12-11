"""Ticket queue for support staff."""

from __future__ import annotations

from typing import Any

import streamlit as st

from api.client import ApiError
from api.endpoints import SupportApi
from auth import session
from components import actions, feedback, layout, tables, ticket_history
from utils import data
from utils.constants import PRIORITIES, STAFF, TICKET_STATUSES
from utils.format import escape, escape_block, label, when

LIMIT = 500
PAGE_SIZE = 25


def assignee(agent_id: str | None, my_id: str) -> str:
    """The API has no staff directory, so other agents are shown by a short id."""
    if not agent_id:
        return "Unassigned"
    return "You" if agent_id == my_id else f"Agent {agent_id[:8]}"


def matching(tickets: list[dict], *, search: str, priority: str | None, agent_id: str | None) -> list[dict]:
    """Filters the API does not offer, applied to the loaded tickets."""
    words = search.lower().split()
    found = []
    for ticket in tickets:
        text = " ".join(
            str(ticket.get(k) or "") for k in ("ticket_number", "subject", "description", "category")
        ).lower()
        if (
            all(word in text for word in words)
            and (priority is None or ticket["priority"] == priority)
            and (agent_id is None or ticket["assigned_agent_id"] == agent_id)
        ):
            found.append(ticket)
    return found


# ---------------------------------------------------------------------- actions
def _queue_update(number: str, status: str, priority: str) -> None:
    state = st.session_state
    changes: dict[str, Any] = {}
    if state[actions.form_key("update_status")] != status:
        changes["status"] = state[actions.form_key("update_status")]
    if state[actions.form_key("update_priority")] != priority:
        changes["priority"] = state[actions.form_key("update_priority")]
    assignment = state[actions.form_key("update_assign")]
    if assignment == "me":
        changes["assigned_agent_id"] = session.current().user["user_id"]
    elif assignment == "auto":
        changes["auto_assign"] = True
    note = (state.get(actions.form_key("update_note")) or "").strip()
    if note:
        changes["note"] = note
    if changes:
        actions.request("ticket_change", kind="update", number=number, changes=changes)
    else:
        feedback.flash("info", "Nothing was changed.")


def _queue_text(kind: str, number: str, field: str) -> None:
    text = (st.session_state.get(actions.form_key(field)) or "").strip()
    if not text:
        feedback.flash("error", "Write a text first.")
        return
    changes = {"text": text}
    if kind == "escalate":
        changes["priority"] = st.session_state[actions.form_key("escalate_priority")]
    actions.request("ticket_change", kind=kind, number=number, changes=changes)


def _change(kind: str, number: str, changes: dict[str, Any]) -> None:
    api = session.api()
    if kind == "update":
        api.update_ticket(number, changes)
        message, fields = "was updated", ("update_status", "update_priority", "update_assign", "update_note")
    elif kind == "reply":
        api.add_ticket_message(number, changes["text"])
        message, fields = "has a new reply for the customer", ("reply_text",)
    elif kind == "note":
        api.add_ticket_message(number, changes["text"], internal=True)
        message, fields = "has a new internal note", ("note_text",)
    else:
        api.escalate_ticket(number, changes["text"], changes["priority"])
        message, fields = "was escalated", ("escalate_text",)
    feedback.flash("success", f"Ticket {number} {message}.")
    for name in fields:
        actions.reset_form(name)


# ------------------------------------------------------------------------- page
def _customer(api: SupportApi, customer_id: str) -> dict[str, Any]:
    return data.cached(("customer", customer_id), lambda: api.customer(customer_id).data)


def _customer_name(api: SupportApi, customer_id: str) -> str:
    try:
        return _customer(api, customer_id)["full_name"]
    except ApiError:  # the list still works without the name
        return f"Customer {customer_id[:8]}"


def _detail(number: str, my_id: str) -> None:
    api = session.api()
    found = feedback.load(lambda: data.cached(("ticket", number), lambda: api.ticket(number).data))
    if found is None:
        return
    ticket = found["ticket"]
    customer = feedback.load(lambda: _customer(api, ticket["customer_id"]))

    left, right = st.columns([3, 2])
    with left, st.container(border=True):
        st.markdown(f"#### {escape(ticket['subject'])}")
        st.markdown(f"{layout.badge(ticket['status'])} {layout.badge(ticket['priority'], label(ticket['priority']) + ' priority')}")
        st.markdown(escape_block(ticket["description"] or ""))
        layout.details([
            ("Ticket", ticket["ticket_number"]),
            ("Category", label(ticket["category"])),
            ("Assigned to", assignee(ticket["assigned_agent_id"], my_id)),
            ("Created", when(ticket["created_at"])),
            ("Last changed", when(ticket["updated_at"])),
        ])
        if ticket["resolution_notes"]:
            layout.details([("Resolution", ticket["resolution_notes"])])
    with right, st.container(border=True):
        st.markdown("**Customer**")
        if customer:
            layout.details([
                ("Name", customer["full_name"]),
                ("Email", customer["email"]),
                ("Phone", customer["phone"] or "Not available"),
                ("City", customer["city"] or "Not available"),
                ("Account", "Active" if customer.get("account_active") else "Inactive"),
            ])

    history_tab, update_tab, reply_tab, note_tab, escalate_tab = st.tabs(
        ["History", "Update", "Reply to customer", "Internal note", "Escalate"], key="staff_ticket_tabs"
    )
    busy = actions.pending("ticket_change") is not None
    with history_tab:
        ticket_history.history(found["history"], staff=True)
    with update_tab, st.form(actions.form_key("update_form")):
        # Which moves are allowed is the backend's rule; a refused one shows its reason.
        st.selectbox("Status", TICKET_STATUSES, index=TICKET_STATUSES.index(ticket["status"]),
                     format_func=label, key=actions.form_key("update_status"))
        st.selectbox("Priority", PRIORITIES, index=PRIORITIES.index(ticket["priority"]),
                     format_func=label, key=actions.form_key("update_priority"))
        st.selectbox("Assignment", ["keep", "me", "auto"], key=actions.form_key("update_assign"),
                     format_func={"keep": "Leave as it is", "me": "Assign to me",
                                  "auto": "Assign to the least busy agent"}.get)
        st.text_area("Note (internal, optional)", max_chars=2000, key=actions.form_key("update_note"))
        st.form_submit_button("Save changes", type="primary", on_click=_queue_update,
                              args=(number, ticket["status"], ticket["priority"]), disabled=busy)
    with reply_tab, st.form(actions.form_key("staff_reply_form")):
        st.text_area("Message the customer will see", max_chars=4000, key=actions.form_key("reply_text"))
        st.form_submit_button("Send to customer", on_click=_queue_text,
                              args=("reply", number, "reply_text"), disabled=busy)
    with note_tab, st.form(actions.form_key("note_form")):
        st.text_area("Internal note (never shown to the customer)", max_chars=4000,
                     key=actions.form_key("note_text"))
        st.form_submit_button("Add internal note", on_click=_queue_text,
                              args=("note", number, "note_text"), disabled=busy)
    with escalate_tab, st.form(actions.form_key("escalate_form")):
        st.text_area("Reason", max_chars=2000, key=actions.form_key("escalate_text"))
        st.selectbox("Priority", PRIORITIES, index=PRIORITIES.index("HIGH"), format_func=label,
                     key=actions.form_key("escalate_priority"))
        st.form_submit_button("Escalate", on_click=_queue_text,
                              args=("escalate", number, "escalate_text"), disabled=busy)
    actions.run("ticket_change", _change, label="Saving…")


def render() -> None:
    user = session.require(*STAFF)
    layout.header("Ticket Management", "Search, update and answer support cases")
    api = session.api()

    search_col, status_col, priority_col = st.columns([3, 2, 2])
    search = search_col.text_input("Search", placeholder="Number, subject or description", key="t_search")
    status = status_col.selectbox("Status", [None, *TICKET_STATUSES], key="t_status",
                                  format_func=lambda v: label(v) if v else "All statuses")
    priority = priority_col.selectbox("Priority", [None, *PRIORITIES], key="t_priority",
                                      format_func=lambda v: label(v) if v else "All priorities")
    mine = st.checkbox("Only tickets assigned to me", key="t_mine")

    loaded = feedback.load(lambda: data.cached(
        ("staff_tickets", status), lambda: data.fetch_all(api.tickets, limit=LIMIT, status=status)
    ))
    if loaded is None:
        return
    tickets, total = loaded
    if total > len(tickets):
        st.caption(f"Searching the newest {len(tickets)} of {total} tickets.")
    found = matching(tickets, search=search, priority=priority,
                     agent_id=user["user_id"] if mine else None)
    if not found:
        layout.empty("No tickets match these filters.", ":material/search_off:")
        return

    page = min(tables.current_page("staff_tickets_page"), (len(found) - 1) // PAGE_SIZE + 1)
    shown = found[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]
    names = {cid: _customer_name(api, cid) for cid in {t["customer_id"] for t in shown}}
    tables.table([
        {
            "Ticket": t["ticket_number"], "Subject": t["subject"], "Priority": label(t["priority"]),
            "Status": label(t["status"]), "Assigned": assignee(t["assigned_agent_id"], user["user_id"]),
            "Customer": names[t["customer_id"]], "Created": when(t["created_at"]),
            "Last changed": when(t["updated_at"]),
        }
        for t in shown
    ], status_columns=["Priority", "Status"])
    tables.pager(len(found), PAGE_SIZE, "staff_tickets_page")

    number = tables.choose(
        "Open a ticket",
        {t["ticket_number"]: f"{t['ticket_number']} · {t['subject']}" for t in found},
        "staff_ticket_choice",
    )
    if number:
        _detail(number, user["user_id"])
