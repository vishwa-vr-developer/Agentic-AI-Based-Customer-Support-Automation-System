"""A customer's support tickets."""

from __future__ import annotations

from typing import Any

import streamlit as st

from auth import session
from components import actions, feedback, layout, tables, ticket_history
from utils import data
from utils.constants import CUSTOMER, TICKET_CATEGORIES
from utils.format import day, escape, label, when

PAGE_SIZE = 20


def _submit_ticket() -> None:
    subject = st.session_state.get(actions.form_key("ticket_subject"), "").strip()
    description = st.session_state.get(actions.form_key("ticket_description"), "").strip()
    if not subject or not description:
        feedback.flash("error", "Enter a subject and a description.")
        return
    actions.request("new_ticket", body={
        "subject": subject, "description": description,
        "category": st.session_state[actions.form_key("ticket_category")],
    })


def _create(body: dict[str, Any]) -> None:
    ticket = session.api().create_ticket(body).data
    feedback.flash("success", f"Ticket {ticket['ticket_number']} was created.")
    for name in ("new_ticket_form", "ticket_subject", "ticket_description", "ticket_category"):
        actions.reset_form(name)


def _submit_reply(number: str) -> None:
    text = st.session_state.get(actions.form_key("ticket_reply"), "").strip()
    if text:
        actions.request("reply", number=number, body=text)
    else:
        feedback.flash("error", "Write a message first.")


def _reply(number: str, body: str) -> None:
    session.api().add_ticket_message(number, body)
    feedback.flash("success", "Your message was added.")
    actions.reset_form("ticket_reply")


def _detail(number: str) -> None:
    api = session.api()
    found = feedback.load(lambda: data.cached(("ticket", number), lambda: api.ticket(number).data))
    if found is None:
        return
    ticket = found["ticket"]
    with st.container(border=True):
        st.markdown(f"#### {escape(ticket['subject'])}")
        st.markdown(f"{layout.badge(ticket['status'])} {layout.badge(ticket['priority'], label(ticket['priority']) + ' priority')}")
        layout.details([
            ("Ticket", ticket["ticket_number"]),
            ("Category", label(ticket["category"])),
            ("Opened", when(ticket["created_at"])),
            ("Resolved", when(ticket["resolved_at"]) if ticket["resolved_at"] else "Not yet"),
        ])
    if ticket["status"] == "ESCALATED":
        st.info("This ticket has been escalated to our support team.", icon=":material/priority_high:")

    ticket_history.history(found["history"], staff=False)

    if ticket["status"] == "CLOSED":
        st.info("This ticket is closed. Open a new ticket if you need more help.", icon=":material/lock:")
        return
    if ticket["status"] == "RESOLVED":
        st.success("This ticket is marked as resolved. Reply if the problem is not solved.")
    with st.form(actions.form_key("reply_form")):
        st.text_area("Your message", max_chars=4000, key=actions.form_key("ticket_reply"))
        st.form_submit_button("Send message", on_click=_submit_reply, args=(number,),
                              disabled=actions.pending("reply") is not None)
    actions.run("reply", _reply, label="Sending…")


def render() -> None:
    session.require(CUSTOMER)
    layout.header("My Support Tickets", "Follow your cases and reply to our team")
    api = session.api()
    page = tables.current_page("my_tickets_page")
    list_tab, new_tab = st.tabs(["My tickets", "New ticket"], key="my_ticket_tabs")

    with new_tab:
        with st.form(actions.form_key("new_ticket_form")):
            st.text_input("Subject", max_chars=255, key=actions.form_key("ticket_subject"))
            st.selectbox("Category", TICKET_CATEGORIES, format_func=label,
                         index=len(TICKET_CATEGORIES) - 1, key=actions.form_key("ticket_category"))
            st.text_area("Description", max_chars=4000, key=actions.form_key("ticket_description"))
            st.form_submit_button("Create ticket", type="primary", on_click=_submit_ticket,
                                  disabled=actions.pending("new_ticket") is not None)
        actions.run("new_ticket", _create, label="Creating your ticket…")

    with list_tab:
        tickets = feedback.load(lambda: data.cached(
            ("my_tickets", page), lambda: api.my_tickets(page=page, page_size=PAGE_SIZE).data
        ))
        if tickets is None:
            return
        if not tickets["items"]:
            layout.empty("You have no support tickets.", ":material/confirmation_number:")
            return
        tables.table([
            {"Ticket": t["ticket_number"], "Subject": t["subject"], "Category": label(t["category"]),
             "Priority": label(t["priority"]), "Status": label(t["status"]), "Opened": day(t["created_at"])}
            for t in tickets["items"]
        ], status_columns=["Priority", "Status"])
        tables.pager(tickets["total"], PAGE_SIZE, "my_tickets_page")
        number = tables.choose("Open a ticket", {
            t["ticket_number"]: f"{t['ticket_number']} · {t['subject']}" for t in tickets["items"]
        }, "my_ticket_choice")
        if number:
            _detail(number)
