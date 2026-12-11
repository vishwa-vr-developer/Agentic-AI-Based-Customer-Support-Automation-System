"""Human approval queue. A decision is shown only after the API has confirmed it."""

from __future__ import annotations

from typing import Any

import streamlit as st

from api.client import ApiError
from api.endpoints import SupportApi
from auth import session
from components import actions, feedback, layout, tables
from utils import data
from utils.constants import STAFF
from utils.format import escape, label, money, when

PAGE_SIZE = 20
CONFIRM = "approval_confirm"
DECIDED = "approval_decisions"  # this session only: the API has no list of decided requests


def _ask(approval_id: str, approve: bool) -> None:
    reason = (st.session_state.get(f"reason_{approval_id}") or "").strip()
    if not reason:
        feedback.flash("error", "Enter the reason for your decision.")
        return
    st.session_state[CONFIRM] = {"approval_id": approval_id, "approve": approve, "reason": reason}


def _cancel() -> None:
    st.session_state.pop(CONFIRM, None)


def _confirm() -> None:
    chosen = st.session_state.pop(CONFIRM, None)
    if chosen:
        actions.request("decide", **chosen)


def _decide(approval_id: str, approve: bool, reason: str) -> None:
    try:
        reply = session.api().decide_approval(approval_id, approve=approve, reason=reason)
    except ApiError as exc:
        if exc.status != 409:
            raise
        feedback.flash("warning", f"Not recorded: {exc.message}")
        return
    approval, workflow = reply.data["approval"], reply.data["workflow"]
    outcome = {
        "Ticket": approval["ticket_number"],
        "Result": label(approval["status"]),
        "Decided": when(approval["decided_at"]),
        "Conversation": "Resumed" if workflow["resumed"] else "No paused conversation",
        "Reply to customer": workflow.get("customer_message") or "",
    }
    st.session_state.setdefault(DECIDED, []).insert(0, outcome)
    resumed = " The customer's conversation was resumed." if workflow["resumed"] else ""
    feedback.flash("success", f"{reply.message}: ticket {approval['ticket_number']}.{resumed}")


def _detail(api: SupportApi, approval_id: str) -> None:
    approval = feedback.load(
        lambda: data.cached(("approval", approval_id), lambda: api.approval(approval_id).data)
    )
    if approval is None:
        return
    customer = feedback.load(lambda: data.cached(
        ("customer", approval["customer_id"]), lambda: api.customer(approval["customer_id"]).data
    ))
    left, right = st.columns([3, 2])
    with left, st.container(border=True):
        st.markdown(f"{layout.badge(approval['status'])} {layout.badge(approval['priority'], label(approval['priority']) + ' priority')}")
        layout.details([
            ("Approval ID", approval["approval_id"]),
            ("Ticket", approval["ticket_number"]),
            ("Conversation", approval["conversation_id"] or "Not started from a chat"),
            ("Reason for escalation", approval["reason"]),
            ("Requested", when(approval["requested_at"])),
            ("Expires", when(approval["expires_at"]) if approval["expires_at"] else "Never"),
        ])
    with right, st.container(border=True):
        st.markdown("**Customer**")
        if customer:
            layout.details([("Name", customer["full_name"]), ("Email", customer["email"]),
                            ("Account", "Active" if customer.get("account_active") else "Inactive")])

    refunds = approval.get("refunds") or []
    if refunds:
        st.markdown("**Refunds awaiting this decision**")
        tables.table([
            {"Refund": r["refund_number"], "Order": r["order_number"],
             "Requested amount": money(r["amount"], r["currency"]),
             "Reason": label(r["reason_code"]), "Status": label(r["status"])}
            for r in refunds
        ], status_columns=["Status"])
        for refund in refunds:
            if refund.get("reason_text"):
                st.markdown(f"Customer's words: {escape(refund['reason_text'])}")
            checks = (refund.get("evaluation") or {}).get("review_reasons") or []
            if checks:
                st.markdown("**Why a person must decide**\n" + "\n".join(
                    f"- {escape(c.get('message', c.get('code', '')))}" for c in checks
                ))
    with st.expander("Case details"):
        st.json(approval["context"])

    if approval["status"] not in ("PENDING", "IN_REVIEW"):
        layout.empty(f"This request is already {label(approval['status']).lower()}.", ":material/task_alt:")
        return

    st.text_area("Decision reason", max_chars=2000, key=f"reason_{approval_id}")
    busy = actions.pending("decide") is not None
    chosen = st.session_state.get(CONFIRM)
    if chosen and chosen["approval_id"] == approval_id:
        verb = "approve" if chosen["approve"] else "reject"
        amounts = ", ".join(money(r["amount"], r["currency"]) for r in refunds)
        st.warning(
            escape(f"You are about to {verb} ticket {approval['ticket_number']}"
                   f"{f' ({amounts})' if amounts else ''}. This cannot be undone."),
            icon=":material/warning:",
        )
        yes, no = st.columns(2)
        yes.button(f"Yes, {verb}", type="primary", on_click=_confirm, key="decide_yes",
                   disabled=busy, width="stretch")
        no.button("Cancel", on_click=_cancel, key="decide_no", disabled=busy, width="stretch")
    else:
        approve, reject = st.columns(2)
        approve.button("Approve", icon=":material/check:", on_click=_ask, args=(approval_id, True),
                       key="approve", disabled=busy, width="stretch")
        reject.button("Reject", icon=":material/close:", on_click=_ask, args=(approval_id, False),
                      key="reject", disabled=busy, width="stretch")


def _pending(api: SupportApi) -> None:
    page = tables.current_page("approvals_page")
    pending = feedback.load(lambda: data.cached(
        ("approvals", page), lambda: api.pending_approvals(page=page, page_size=PAGE_SIZE).data
    ))
    if pending is None:
        return
    if not pending["items"]:
        layout.empty("Nothing is waiting for a decision.", ":material/task_alt:")
        return
    st.caption(f"{pending['total']} waiting, oldest first.")
    tables.table([
        {"Ticket": a["ticket_number"], "Priority": label(a["priority"]), "Reason": a["reason"],
         "Requested": when(a["requested_at"]),
         "Expires": when(a["expires_at"]) if a["expires_at"] else "Never"}
        for a in pending["items"]
    ], status_columns=["Priority"])
    tables.pager(pending["total"], PAGE_SIZE, "approvals_page")
    approval_id = tables.choose("Review a request", {
        a["approval_id"]: f"{a['ticket_number']} · {a['reason']}" for a in pending["items"]
    }, "approval_choice")
    if approval_id:
        _detail(api, approval_id)


def _history(api: SupportApi) -> None:
    decided: list[dict[str, Any]] = st.session_state.get(DECIDED, [])
    st.markdown("**Your decisions in this session**")
    if decided:
        tables.table(decided, status_columns=["Result"])
    else:
        st.caption("None yet.")
    st.markdown("**Recently decided refunds**")
    refunds = feedback.load(lambda: data.cached(
        ("decided_refunds",), lambda: api.refunds(page_size=100).data["items"]
    ))
    rows = [
        {"Refund": r["refund_number"], "Order": r["order_number"],
         "Amount": money(r["amount"], r["currency"]), "Status": label(r["status"]),
         "Decided": when(r["decided_at"]), "Reason given": r.get("decision_notes") or ""}
        for r in refunds or [] if r["decided_at"]
    ]
    if rows:
        tables.table(rows, status_columns=["Status"])
    elif refunds is not None:
        st.caption("No decided refunds among the latest 100 requests.")


def render() -> None:
    session.require(*STAFF)
    layout.header("Human Approvals", "Requests the assistant is not allowed to decide alone")
    api = session.api()
    pending_tab, decided_tab = st.tabs(["Pending", "Decided"], key="approval_tabs")
    with pending_tab:
        _pending(api)
    with decided_tab:
        _history(api)
    actions.run("decide", _decide, label="Recording your decision…")
