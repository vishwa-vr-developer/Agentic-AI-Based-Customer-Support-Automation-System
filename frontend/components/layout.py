"""Page frame: styles, header, statistic cards, badges and navigation."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import streamlit as st

from components import feedback
from utils import data
from utils.constants import TONES
from utils.format import escape, label

STYLES = Path(__file__).resolve().parent.parent / "styles" / "main.css"
PAGES = "_pages"  # navigation key -> st.Page, set by app.py


def apply_styles() -> None:
    st.html(f"<style>{STYLES.read_text(encoding='utf-8')}</style>")


def header(title: str, subtitle: str | None = None, *, refresh: bool = True) -> None:
    left, right = st.columns([5, 1], vertical_alignment="bottom")
    with left:
        st.title(escape(title))
        if subtitle:
            st.caption(escape(subtitle))
    if refresh:
        right.button("Refresh", icon=":material/refresh:", key="refresh", on_click=data.invalidate,
                     width="stretch")
    # Always present, so a message appearing or going does not move (and reset) what follows.
    with st.container():
        feedback.show()


def stats(cards: Sequence[tuple[str, object, str | None]], *, per_row: int = 4) -> None:
    """``(label, value, help)`` cards."""
    for start in range(0, len(cards), per_row):
        columns = st.columns(per_row)
        for column, (name, value, hint) in zip(columns, cards[start:start + per_row]):
            column.metric(name, value, help=hint, border=True)


def badge(value: str | None, text: str | None = None) -> str:
    """Markdown for a coloured status label."""
    return f":{TONES.get(value or '', 'gray')}-badge[{escape(text or label(value))}]"


def empty(message: str, icon: str = ":material/inbox:") -> None:
    st.info(message, icon=icon)


def details(pairs: Sequence[tuple[str, object]]) -> None:
    """Name and value lines. Values are plain text."""
    st.markdown("  \n".join(f"**{name}:** {escape(value)}" for name, value in pairs))


def go(page: str) -> None:
    """Switch to another page of the current user's navigation, if there is one."""
    target = st.session_state.get(PAGES, {}).get(page)
    if target is not None:
        st.switch_page(target)
