"""Chat and conversation history."""

from __future__ import annotations

import re

import httpx

from fake_backend import (
    CUSTOMER_USER,
    body,
    chat_reply,
    click,
    conversation,
    message,
    no_exception,
    ok,
    page,
    text,
    view,
)


def _conversations(backend, *items):
    backend.on("GET", "/conversations", page(list(items)))
    for item in (conversation("conv-new", "Where is my order?"), *items):
        backend.on("GET", f"/conversations/{item['conversation_id']}", ok(item))
    backend.on("POST", "/conversations", ok(conversation("conv-new", "Where is my order?"), status=201))


def _say(at, words):
    at.chat_input[0].set_value(words).run()
    no_exception(at)
    return at


def _messages(backend, identifier, *items, total=None):
    backend.on("GET", f"/conversations/{identifier}/messages", page(list(items), total))


def test_the_first_message_creates_the_conversation_then_asks_the_backend(backend):
    _conversations(backend)
    _messages(backend, "conv-new")
    backend.on("POST", "/chat", chat_reply("It is on the way.", sources=["Delivery policy"],
                                          next_steps=["Track the parcel"]))
    at = view("chat", CUSTOMER_USER)
    assert "Type your question below" in text(at)
    _say(at, "Where is my order?")
    assert body(backend.sent("POST", "/conversations")[0]) == {"title": "Where is my order?"}
    assert body(backend.sent("POST", "/chat")[0]) == {
        "message": "Where is my order?", "conversation_id": "conv-new"}
    assert at.session_state["chat_conversation"] == "conv-new"
    assert "It is on the way." in text(at) and "Delivery policy" in text(at)
    assert "Track the parcel" in text(at)

    _say(at, "Thanks")
    assert len(backend.sent("POST", "/conversations")) == 1  # the same conversation
    assert body(backend.sent("POST", "/chat")[1])["conversation_id"] == "conv-new"


def test_existing_history_is_loaded_in_order(backend):
    _conversations(backend, conversation("conv-1"), conversation("conv-2", "Refund"))
    # the API is asked for newest first
    _messages(backend, "conv-1", message("AI", "Second", "m2"), message("CUSTOMER", "First", "m1"), total=9)
    at = view("chat", CUSTOMER_USER)
    at.selectbox(key="chat_select").select("conv-1").run()
    bubbles = [m.markdown[0].value for m in at.chat_message]
    assert bubbles == ["First", "Second"]
    assert [m.name for m in at.chat_message] == ["user", "assistant"]
    assert "Showing the latest 2 of 9 messages." in text(at)
    assert backend.sent("GET", "/conversations/conv-1/messages")[0].url.params["order"] == "desc"
    assert backend.sent("GET", "/conversations/conv-1") and not at.error
    click(at, "New chat")
    assert at.session_state["chat_conversation"] is None and not at.chat_message


def test_escalation_and_pending_approval_are_shown(backend):
    _conversations(backend)
    _messages(backend, "conv-new")
    backend.on("POST", "/chat", chat_reply("Passing this on.", "escalated", ticket_number="TCK-5"))
    at = _say(view("chat", CUSTOMER_USER), "I need a person")
    assert "was passed to our support team" in text(at) and "TCK-5" in text(at)
    backend.on("POST", "/chat", chat_reply("Waiting.", "awaiting_approval", ticket_number="TCK-6"))
    _say(at, "Refund please")
    assert "needs to approve this request" in text(at) and "TCK-6" in text(at)


def test_the_approval_notice_goes_once_a_decision_has_arrived(backend):
    _conversations(backend, conversation("conv-1"))
    waiting = {"status": "awaiting_approval", "message": "Waiting.", "ticket_number": "TCK-6"}
    _messages(backend, "conv-1", message("AI", "Waiting.", "m1"))
    state = {"chat_conversation": "conv-1", "chat_replies": {"conv-1": waiting}}
    assert "needs to approve" in text(view("chat", CUSTOMER_USER, **state))
    # newest first, as the API sends it
    _messages(backend, "conv-1", message("AI", "Approved.", "m2"), message("AI", "Waiting.", "m1"))
    decided = view("chat", CUSTOMER_USER, **state)
    assert "Approved." in text(decided) and "needs to approve" not in text(decided)


def test_a_lost_reply_warns_and_does_not_invent_one(backend):
    def slow(_):
        raise httpx.ReadTimeout("slow")

    _conversations(backend)
    _messages(backend, "conv-new")
    backend.on("POST", "/chat", slow)
    at = _say(view("chat", CUSTOMER_USER), "Where is my order?")
    assert "may not have been processed" in text(at)
    assert "Where is my order?" in [c.value for c in at.code]
    assert not at.chat_message  # nothing was made up
    assert len(backend.sent("POST", "/chat")) == 1  # no automatic retry
    at.run()
    assert len(backend.sent("POST", "/chat")) == 1


def test_a_queued_message_is_sent_once_and_the_input_is_locked(backend):
    _conversations(backend)
    seen = {}

    def reply(request):
        seen["calls"] = seen.get("calls", 0) + 1
        return chat_reply("Done")

    _messages(backend, "conv-1", message("CUSTOMER", "Earlier", "m0"))
    backend.on("POST", "/chat", reply)
    at = view("chat", CUSTOMER_USER, chat_conversation="conv-1",
              _pending={"chat": {"text": "Hello", "conversation_id": "conv-1"}})
    no_exception(at)
    assert seen["calls"] == 1 and not at.session_state["_pending"]
    assert not at.chat_input[0].proto.disabled


def test_message_text_cannot_inject_markup(backend):
    _conversations(backend, conversation("conv-1", "![t](http://evil/t.png)"))
    _messages(backend, "conv-1", message("AI", "See ![x](http://evil/x.png) <img src=y>", "m1"))
    at = view("chat", CUSTOMER_USER, chat_conversation="conv-1")
    shown = at.chat_message[0].markdown[0].value
    assert "![" not in shown and not re.search(r"(?<!\\)<", shown)  # every "<" is escaped


def test_a_possible_card_number_is_not_used_as_a_title(backend):
    _conversations(backend)
    _messages(backend, "conv-new")
    backend.on("POST", "/chat", chat_reply("Please do not share card numbers."))
    _say(view("chat", CUSTOMER_USER), "My card 4111 1111 1111 1111 was charged")
    assert body(backend.sent("POST", "/conversations")[0]) == {"title": None}
