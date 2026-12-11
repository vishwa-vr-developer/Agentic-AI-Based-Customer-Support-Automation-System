"""Sign in. There is no registration page: the backend does not offer registration."""

from __future__ import annotations

import streamlit as st

from api.client import ApiError
from auth import session
from components import actions, feedback


def _submit() -> None:
    email = st.session_state.get("login_email", "").strip()
    password = st.session_state.get("login_password", "")
    st.session_state["login_password"] = ""  # not kept after this click
    if "@" not in email:
        feedback.flash("error", "Enter your email address.")
    elif not password:
        feedback.flash("error", "Enter your password.")
    else:
        actions.request("login", email=email, password=password)


def _sign_in(email: str, password: str) -> None:
    try:
        session.login(email, password)
    except ApiError as exc:
        if exc.status != 401:
            raise
        feedback.flash("error", "Incorrect email or password.")


def render() -> None:
    _, middle, _ = st.columns([1, 2, 1])
    with middle:
        st.title("Customer Support")
        st.caption("Sign in to see your orders, chat with our assistant and manage support cases.")
        notice = st.session_state.pop(session.NOTICE, None)
        if notice:
            st.info(notice, icon=":material/lock_clock:")
        feedback.show()
        with st.form("login_form"):
            st.text_input("Email", key="login_email", autocomplete="username")
            st.text_input("Password", type="password", key="login_password",
                          autocomplete="current-password")
            st.form_submit_button("Sign in", type="primary", width="stretch", on_click=_submit,
                                  disabled=actions.pending("login") is not None)
        st.caption("Accounts are created by your administrator.")
        actions.run("login", _sign_in, label="Signing in…")
