"""Tables with coloured statuses, and server-side pagination."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import pandas as pd
import streamlit as st

from utils.constants import LABELS, TONES
from utils.format import label

_COLOURS = {
    "green": "#dcfce7", "orange": "#ffedd5", "red": "#fee2e2", "blue": "#dbeafe", "gray": "#f1f5f9",
}
# Display label -> colour, so cells can be styled after formatting.
_BY_LABEL = {label(value): _COLOURS[tone] for value, tone in TONES.items()}
_BY_LABEL.update({text: _COLOURS[TONES[value]] for value, text in LABELS.items() if value in TONES})


def table(rows: Sequence[dict[str, Any]], *, status_columns: Sequence[str] = ()) -> None:
    frame = pd.DataFrame(rows)
    coloured = [c for c in status_columns if c in frame.columns]
    data: Any = frame
    if coloured:
        data = frame.style.map(
            lambda cell: f"background-color: {_BY_LABEL[cell]}; color: #111827" if cell in _BY_LABEL else "",
            subset=coloured,
        )
    st.dataframe(data, hide_index=True, width="stretch")


def current_page(key: str) -> int:
    return int(st.session_state.get(key) or 1)


def pager(total: int, page_size: int, key: str) -> None:
    """Page buttons under a table; read the choice with :func:`current_page`."""
    pages = math.ceil(total / page_size)
    if pages > 1:
        st.pagination(pages, key=key)


def choose(prompt: str, options: dict[str, str], key: str) -> str | None:
    """Select one record. ``options`` maps ids to plain-text descriptions."""
    if st.session_state.get(key) not in options:
        st.session_state.pop(key, None)  # the record left the list
    return st.selectbox(prompt, list(options), index=None, format_func=options.get, key=key,
                        placeholder="Choose…")
