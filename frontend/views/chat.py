"""The support chat. Every reply comes from the backend's LangGraph workflow."""

from __future__ import annotations

import re
from typing import Any

import streamlit as st

from api.client import ApiError
from auth import session
from components import actions, feedback, layout
from utils import data
from utils.constants import CUSTOMER
from utils.format import day, escape, escape_block, when

CURRENT = "chat_conversation"
REPLIES = "chat_replies"  # conversation id -> last reply of this session
UNSENT = "chat_unsent"
_HISTORY = 100
_CARD_LIKE = re.compile(r"(?:\d[ -]?){12,}")


def _title(text: str) -> str | None:
    """From the first message. None if it might hold a card number, which a cut could split."""
    line = " ".join(text.split())
    if _CARD_LIKE.search(line):
        return None
    return line if len(line) <= 60 else f"{line[:57].rsplit(' ', 1)[0]}…"


def _submit() -> None:
    text = (st.session_state.get("chat_text") or "").strip()
    if text:
        actions.request("chat", text=text, conversation_id=st.session_state.get(CURRENT))


def _send(text: str, conversation_id: str | None) -> None:
    api = session.api()
    if conversation_id is None:
        # Created first, so that the history can be found even if the reply is lost.
        conversation_id = api.create_conversation(_title(text)).data["conversation_id"]
        st.session_state[CURRENT] = conversation_id
    try:
        reply = api.chat(text, conversation_id).data
    except ApiError as exc:
        st.session_state[UNSENT] = text
        if not exc.outcome_unknown:
            raise
        feedback.flash(
            "warning",
            f"{exc.message} Your message may not have been processed: check the conversation "
            "before sending it again.",
        )
        return
    st.session_state.pop(UNSENT, None)
    st.session_state.setdefault(REPLIES, {})[conversation_id] = reply


def _select() -> None:
    st.session_state[CURRENT] = st.session_state["chat_select"] or None
    st.session_state.pop(UNSENT, None)


def _new() -> None:
    st.session_state[CURRENT] = None
    st.session_state.pop(UNSENT, None)


def _message(sender: str, content: str, at: str | None = None) -> None:
    with st.chat_message("user" if sender == "CUSTOMER" else "assistant"):
        if sender == "HUMAN_AGENT":
            st.caption("Support agent")
        st.markdown(escape_block(content))
        if at:
            st.caption(escape(when(at)))


def _notices(reply: dict[str, Any] | None, status: str | None) -> None:
    ticket = reply.get("ticket_number") if reply else None
    reference = f" Your ticket is **{escape(ticket)}**." if ticket else ""
    if reply and reply["status"] == "awaiting_approval":
        st.warning(f"A member of our team needs to approve this request.{reference}",
                   icon=":material/hourglass_top:")
    elif reply and reply["status"] == "failed":
        st.error("The assistant could not complete this request.", icon=":material/error:")
    elif (reply and reply["status"] == "escalated") or status == "ESCALATED":
        st.info(f"This conversation was passed to our support team.{reference}",
                icon=":material/support_agent:")
    elif ticket:
        st.info(f"Ticket **{escape(ticket)}** was created.", icon=":material/confirmation_number:")
    if reply and reply.get("sources"):
        st.caption(escape("Based on: " + ", ".join(reply["sources"])))
    if reply and reply.get("next_steps"):
        st.markdown("**Next steps**\n" + "\n".join(f"- {escape(step)}" for step in reply["next_steps"]))


def render() -> None:
    session.require(CUSTOMER)
    layout.header("AI Support Chat", "Ask about orders, payments, refunds and our policies")
    api = session.api()
    found = feedback.load(
        lambda: data.cached(("conversations",), lambda: api.conversations(page_size=100).data["items"])
    )
    conversations = {c["conversation_id"]: c for c in found or []}
    current = st.session_state.get(CURRENT)
    busy = actions.pending("chat")

    selected = None
    if current:
        selected = feedback.load(
            lambda: data.cached(("conversation", current), lambda: api.conversation(current).data)
        )
        if selected:  # fresher than the list, which may not even include it
            conversations[current] = selected

    options = ["", *conversations]
    if current and current not in conversations:
        options.insert(1, current)  # could not be loaded: keep the choice visible

    def describe(conversation_id: str) -> str:
        if not conversation_id:
            return "New conversation"
        item = conversations.get(conversation_id)
        if item is None:
            return "Current conversation"
        return f"{item['title'] or 'Conversation'} · {day(item['created_at'])}"

    st.session_state["chat_select"] = current or ""
    picker, new = st.columns([4, 1], vertical_alignment="bottom")
    picker.selectbox("Conversation", options, key="chat_select", format_func=describe,
                     on_change=_select, disabled=busy is not None)
    new.button("New chat", icon=":material/add_comment:", on_click=_new, key="chat_new",
               disabled=busy is not None, width="stretch")

    history = None
    if current:
        history = feedback.load(
            lambda: data.cached(
                ("messages", current),
                lambda: api.messages(current, page_size=_HISTORY, order="desc").data,
            ),
            "Loading the conversation…",
        )

    reply = st.session_state.get(REPLIES, {}).get(current)
    box = st.container(height=460, border=True)
    with box:
        messages = list(reversed(history["items"])) if history else []
        if history and history["total"] > len(messages):
            st.caption(f"Showing the latest {len(messages)} of {history['total']} messages.")
        for message in messages:
            _message(message["sender"], message["content"], message["created_at"])
        if reply and any(m["content"] == reply["message"] for m in messages[:-1]):
            reply = None  # something newer arrived, such as a staff decision: its notice is stale
        # Recording is best effort in the backend: never hide a reply it did not store.
        if reply and history is not None and not any(m["content"] == reply["message"] for m in messages):
            _message("AI", reply["message"])
        if busy:
            _message("CUSTOMER", busy["text"])
        elif not messages and not reply:
            st.caption("Hello! Type your question below to start.")

    _notices(reply, selected["status"] if selected else None)
    unsent = st.session_state.get(UNSENT)
    if unsent:
        st.caption("Your last message, in case you need to send it again:")
        st.code(unsent, language=None, wrap_lines=True)

    st.chat_input("Describe how we can help…", key="chat_text", max_chars=4000, on_submit=_submit,
                  disabled=busy is not None)
    with box:
        actions.run("chat", _send, label="The assistant is working on your question…")
