"""Streamlit entry point. Run from the repository root::

    streamlit run frontend/app.py

The app only talks to the FastAPI backend over HTTP (see ``api/``).
"""

from __future__ import annotations

import streamlit as st

import navigation
from auth import session
from components import layout
from utils.format import escape
from views import login

st.set_page_config(page_title="Customer Support", page_icon=":material/support_agent:", layout="wide")
layout.apply_styles()

auth = session.current()
pages = navigation.build(auth.user["role"]) if auth else {}
if auth and not pages:
    session.logout("Your account has no pages in this application.")
    auth = None

if auth is None:
    st.navigation([st.Page(login.render, title="Sign in", default=True)], position="hidden").run()
else:
    st.session_state[layout.PAGES] = pages
    page = st.navigation(list(pages.values()))
    with st.sidebar:
        st.markdown(f"**{escape(auth.user['full_name'])}**")
        st.markdown(layout.badge(auth.user["role"]))
        st.button("Sign out", icon=":material/logout:", on_click=session.logout, key="logout",
                  width="stretch")
    page.run()
