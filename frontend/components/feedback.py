"""Success, warning and error messages."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

import streamlit as st

from api.client import ApiError
from utils.format import escape

_FLASH = "_flash"
_ICONS = {
    "success": ":material/check_circle:", "info": ":material/info:",
    "warning": ":material/warning:", "error": ":material/error:",
}
Kind = Literal["success", "info", "warning", "error"]


def flash(kind: Kind, message: str) -> None:
    """A message that survives the next rerun. ``message`` is plain text."""
    st.session_state.setdefault(_FLASH, []).append((kind, message))


def show() -> None:
    for kind, message in st.session_state.pop(_FLASH, []):
        getattr(st, kind)(escape(message), icon=_ICONS[kind])


def error(exc: ApiError) -> None:
    st.error(escape(exc.message), icon=_ICONS["error"])


def load(loader: Callable[[], Any], label: str = "Loading…") -> Any:
    """Run ``loader`` with a spinner. Shows the problem and returns None if it fails."""
    try:
        with st.spinner(label):
            return loader()
    except ApiError as exc:
        error(exc)
        return None
