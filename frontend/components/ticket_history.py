"""The timeline of a ticket.

The API sends customers only customer-visible entries; internal notes arrive for staff.
"""

from __future__ import annotations

from typing import Any

import streamlit as st

from utils.format import escape, escape_block, label, when

_MESSAGES = ("CUSTOMER_MESSAGE", "STAFF_REPLY", "INTERNAL_NOTE")


def history(events: list[dict[str, Any]], *, staff: bool) -> None:
    if not events:
        st.caption("Nothing has been recorded on this ticket yet.")
    for event in events:
        by = event["by"]
        who = ("Customer" if staff else "You") if by == "CUSTOMER" else label(by)
        kind = event["type"]
        if kind in _MESSAGES:
            with st.container(border=True):
                note = " :orange-badge[Internal note]" if kind == "INTERNAL_NOTE" else ""
                st.markdown(f"**{escape(who)}**{note}")
                st.markdown(escape_block(event["message"] or ""))
                st.caption(escape(when(event["at"])))
            continue
        text = label(kind)
        # Assignment values are internal user ids, so only the fact is shown.
        if kind in ("STATUS_CHANGED", "PRIORITY_CHANGED") and event["new_value"]:
            text = f"{text}: {label(event['old_value'])} → {label(event['new_value'])}"
        extra = f": {event['message']}" if event["message"] and kind != "CREATED" else ""
        st.caption(escape(f"{when(event['at'])} · {who} · {text}{extra}"))
