"""A short per-session cache, so that a widget click does not refetch the whole page.

Deliberately not ``st.cache_data``: that is shared by all users of the server.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import streamlit as st

_CACHE = "_cache"
TTL_SECONDS = 30.0


def cached(key: tuple, loader: Callable[[], Any]) -> Any:
    cache = st.session_state.setdefault(_CACHE, {})
    hit = cache.get(key)
    if hit and time.monotonic() - hit[0] < TTL_SECONDS:
        return hit[1]
    value = loader()
    cache[key] = (time.monotonic(), value)
    return value


def invalidate() -> None:
    st.session_state.pop(_CACHE, None)


def fetch_all(fetch: Callable[..., Any], *, limit: int = 500, **params: Any) -> tuple[list[dict], int]:
    """Follow pagination up to ``limit`` records. Returns them and the true total."""
    items: list[dict] = []
    page = 1
    while True:
        data = fetch(page=page, page_size=100, **params).data
        items += data["items"]
        if not data["items"] or len(items) >= min(data["total"], limit):
            return items[:limit], data["total"]
        page += 1
