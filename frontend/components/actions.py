"""Submit-once actions.

A button's ``on_click`` queues the action. On the following run the button is drawn
disabled, and :func:`run` takes the action out of the queue before performing it, so a
second click or an interrupted run cannot send it twice.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import streamlit as st

from api.client import ApiError
from components import feedback

_PENDING = "_pending"
_FORMS = "_forms"


def request(action: str, /, **payload: Any) -> None:
    st.session_state.setdefault(_PENDING, {})[action] = payload


def pending(name: str) -> dict[str, Any] | None:
    return st.session_state.get(_PENDING, {}).get(name)


def run(name: str, action: Callable[..., None], *, label: str = "Working…") -> None:
    """Perform the queued action, if any, then redraw the page with its outcome."""
    payload = st.session_state.get(_PENDING, {}).pop(name, None)
    if payload is None:
        return
    with st.spinner(label):
        try:
            action(**payload)
        except ApiError as exc:
            if exc.outcome_unknown:
                feedback.flash(
                    "warning", f"{exc.message} Check whether it went through before trying again."
                )
            else:
                feedback.flash("error", exc.message)
    st.rerun()


def form_key(name: str) -> str:
    """A key that changes after :func:`reset_form`, which empties the form's widgets."""
    return f"{name}_{st.session_state.get(_FORMS, {}).get(name, 0)}"


def reset_form(name: str) -> None:
    forms = st.session_state.setdefault(_FORMS, {})
    forms[name] = forms.get(name, 0) + 1
