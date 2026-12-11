"""The signed-in user.

The access token is kept in ``st.session_state``: server memory belonging to one browser
tab. It is never written to the page, a cookie, the URL or disk, so reloading the tab
signs the user out. Hiding a page here is convenience only; the API enforces roles.
"""

from __future__ import annotations

import ipaddress
import time
from dataclasses import dataclass, field
from typing import Any

import streamlit as st

from api.endpoints import SupportApi
from config import load_settings
from utils import data

AUTH = "auth"
NOTICE = "_notice"
EXPIRED = "Your session has expired. Please sign in again."


@dataclass
class Auth:
    token: str = field(repr=False)
    expires_at: float
    user: dict[str, Any]


def api() -> SupportApi:
    """A client acting as the signed-in user."""
    auth: Auth | None = st.session_state.get(AUTH)
    return SupportApi(
        load_settings(),
        token=auth.token if auth else None,
        on_unauthorized=_expire,
        on_write=data.invalidate,
    )


def browser_address() -> str | None:
    """The browser's address: from the reverse proxy if there is one, else the connection."""
    try:
        # The last entry is the one written by the proxy nearest to this server.
        found = (st.context.headers.get("X-Forwarded-For") or "").split(",")[-1].strip()
        found = found or st.context.ip_address
        return str(ipaddress.ip_address(found)) if found else None
    except Exception:  # sign-in must work even if this cannot be determined
        return None


def login(email: str, password: str) -> None:
    """Raises :class:`api.client.ApiError`. Nothing is stored unless both calls succeed."""
    settings = load_settings()
    token = SupportApi(settings).login(email, password, browser_address()).data
    user = SupportApi(settings, token=token["access_token"]).me().data
    st.session_state.clear()  # nothing of a previous user survives
    st.session_state[AUTH] = Auth(
        token["access_token"], time.time() + token["expires_in"], user
    )


def logout(notice: str | None = None) -> None:
    st.session_state.clear()
    if notice:
        st.session_state[NOTICE] = notice


def _expire() -> None:
    logout(EXPIRED)
    st.rerun()


def current() -> Auth | None:
    auth: Auth | None = st.session_state.get(AUTH)
    if auth and time.time() >= auth.expires_at:
        logout(EXPIRED)
        return None
    return auth


def require(*roles: str) -> dict[str, Any]:
    """Stop the page unless a user with one of ``roles`` (or any user) is signed in."""
    auth = current()
    if auth is None:
        st.warning("Please sign in to continue.")
        st.stop()
    if roles and auth.user["role"] not in roles:
        st.error("You do not have access to this page.")
        st.stop()
    return auth.user
