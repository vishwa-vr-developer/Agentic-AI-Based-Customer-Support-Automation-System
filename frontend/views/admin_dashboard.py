"""Operational figures for administrators, only where the API provides them."""

from __future__ import annotations

from typing import Any

import streamlit as st

from api.endpoints import SupportApi
from auth import session
from components import feedback, layout, tables
from utils import data
from utils.constants import ADMIN, REFUND_PENDING_STATUSES
from utils.format import label, when


def _load(api: SupportApi) -> dict[str, Any]:
    def total(reply) -> int:
        return reply.data["total"]

    tickets = total(api.tickets(page_size=1))
    resolved = total(api.tickets(status="RESOLVED", page_size=1)) + total(
        api.tickets(status="CLOSED", page_size=1))
    return {
        "tickets": tickets,
        "resolved": resolved,
        "refunds": sum(total(api.refunds(status=s, page_size=1)) for s in REFUND_PENDING_STATUSES),
        "approvals": total(api.pending_approvals(page_size=1)),
        "documents": total(api.documents(page_size=1)),
        "recent": api.tickets(page_size=10).data["items"],
        "health": api.health().data,
    }


def render() -> None:
    session.require(ADMIN)
    layout.header("Admin Dashboard", "Operations overview")
    api = session.api()
    figures = feedback.load(lambda: data.cached(("admin",), lambda: _load(api)))
    if figures is None:
        return
    layout.stats([
        ("Support tickets", figures["tickets"], "All statuses"),
        ("Open tickets", figures["tickets"] - figures["resolved"], "Not yet resolved or closed"),
        ("Resolved tickets", figures["resolved"], "Resolved or closed"),
        ("Pending refunds", figures["refunds"], "Waiting for a decision"),
        ("Pending approvals", figures["approvals"], None),
        ("Knowledge documents", figures["documents"], "Current versions"),
    ], per_row=3)

    st.subheader("System status")
    health = figures["health"]
    st.markdown(" ".join(
        layout.badge("ok" if value in ("ok", "configured") else "failed",
                     f"{label(name)}: {label(value).lower()}")
        for name, value in health["checks"].items()
    ) or layout.badge("ok" if health["status"] == "ok" else "failed", health["status"]))

    st.subheader("Newest tickets")
    if figures["recent"]:
        tables.table([
            {"Ticket": t["ticket_number"], "Subject": t["subject"], "Priority": label(t["priority"]),
             "Status": label(t["status"]), "Created": when(t["created_at"])}
            for t in figures["recent"]
        ], status_columns=["Priority", "Status"])
    else:
        layout.empty("There are no tickets yet.")

    st.subheader("Not available yet")
    st.info(
        "**Total customers** and **recent agent activity** are not shown: the backend has no "
        "endpoint that provides them.",
        icon=":material/info:",
    )
