"""Refund history and requests. Eligibility is decided by the backend only."""

from __future__ import annotations

import json
import uuid
from typing import Any

import streamlit as st

from api.client import ApiError
from auth import session
from components import actions, feedback, layout, tables
from utils import data
from utils.constants import CUSTOMER, REFUND_REASONS
from utils.format import day, label, money, when

PAGE_SIZE = 20
_KEYS = "refund_keys"  # request contents -> Idempotency-Key, until the server answers


def _submit() -> None:
    state = st.session_state
    order = state.get(actions.form_key("refund_order"))
    if not order:
        feedback.flash("error", "Choose the order you want a refund for.")
        return
    body: dict[str, Any] = {"order_number": order, "reason_code": state[actions.form_key("refund_reason")]}
    text = (state.get(actions.form_key("refund_text")) or "").strip()
    if text:
        body["reason_text"] = text
    amount = state.get(actions.form_key("refund_amount"))
    if amount:
        body["amount"] = f"{amount:.2f}"
    actions.request("refund", body=body)


def _send(body: dict[str, Any]) -> None:
    keys = st.session_state.setdefault(_KEYS, {})
    signature = json.dumps(body, sort_keys=True)
    key = keys.setdefault(signature, f"ui-{uuid.uuid4().hex}")
    try:
        reply = session.api().create_refund(body, key)
    except ApiError as exc:
        if exc.outcome_unknown:  # same key on retry, so it cannot be recorded twice
            feedback.flash("warning", f"{exc.message} It is safe to submit the same request again.")
            return
        keys.pop(signature, None)
        if exc.code != "REFUND_NOT_ALLOWED":
            raise
        reasons = [d["message"] for d in exc.details or [] if d["message"] != exc.message]
        feedback.flash("error", " ".join([f"{exc.message}.", *reasons]))
        return
    keys.pop(signature, None)
    refund, ticket = reply.data["refund"], reply.data.get("ticket_number")
    parts = [reply.message.rstrip(".") + "."]
    if refund:
        parts.append(f"Request {refund['refund_number']}: {label(refund['status']).lower()}.")
    if ticket:
        parts.append(f"Ticket {ticket}.")
    feedback.flash("success" if reply.status == 201 else "info", " ".join(parts))
    actions.reset_form("refund")
    for name in ("refund_order", "refund_reason", "refund_text", "refund_amount"):
        actions.reset_form(name)


def _history(refunds: dict[str, Any]) -> None:
    if not refunds["items"]:
        layout.empty("You have not requested any refunds.", ":material/currency_exchange:")
        return
    tables.table([
        {
            "Refund": r["refund_number"],
            "Order": r["order_number"],
            "Requested": day(r["requested_at"]),
            "Amount": money(r["amount"], r["currency"]),
            "Reason": REFUND_REASONS.get(r["reason_code"], label(r["reason_code"])),
            "Status": label(r["status"]),
            "Decided": when(r["decided_at"]) if r["decided_at"] else "Not yet",
            "Money returned": "Yes" if r["money_returned"] else "No",
        }
        for r in refunds["items"]
    ], status_columns=["Status"])
    tables.pager(refunds["total"], PAGE_SIZE, "refunds_page")
    st.caption(
        "Approved means the refund is authorised. It has been paid only when "
        "'Money returned' says Yes."
    )


def render() -> None:
    session.require(CUSTOMER)
    layout.header("My Refunds", "Request a refund and follow its status")
    api = session.api()
    page = tables.current_page("refunds_page")
    history_tab, request_tab = st.tabs(["My requests", "Request a refund"], key="refund_tabs")

    with history_tab:
        refunds = feedback.load(lambda: data.cached(
            ("refunds", page), lambda: api.refunds(page=page, page_size=PAGE_SIZE).data
        ))
        if refunds is not None:
            _history(refunds)

    with request_tab:
        orders = feedback.load(lambda: data.cached(("all_orders",), lambda: data.fetch_all(api.my_orders)[0]))
        if orders is None:
            return
        if not orders:
            layout.empty("You have no orders to request a refund for.")
            return
        names = {
            o["order_number"]: f"{o['order_number']} · {day(o['ordered_at'])} · "
            f"{money(o['total_amount'], o['currency'])} · {label(o['status'])}"
            for o in orders
        }
        busy = actions.pending("refund") is not None
        with st.form(actions.form_key("refund")):
            st.selectbox("Order", list(names), index=None, format_func=names.get,
                         placeholder="Choose an order", key=actions.form_key("refund_order"))
            st.selectbox("Reason", list(REFUND_REASONS), format_func=REFUND_REASONS.get,
                         key=actions.form_key("refund_reason"))
            st.text_area("What happened? (optional)", max_chars=4000, key=actions.form_key("refund_text"))
            st.number_input("Amount (optional)", min_value=0.01, value=None, step=1.0, format="%.2f",
                            help="Leave empty to request the full refundable amount.",
                            key=actions.form_key("refund_amount"))
            st.form_submit_button("Submit request", type="primary", on_click=_submit, disabled=busy)
        st.caption("Our system checks eligibility after you submit and tells you the result.")
        actions.run("refund", _send, label="Checking your request…")
