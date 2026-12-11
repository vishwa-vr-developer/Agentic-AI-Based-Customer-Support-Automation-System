from __future__ import annotations

import streamlit as st

from api.client import ApiError
from auth import session
from components import actions, feedback, layout
from utils.format import label


def _submit() -> None:
    state = st.session_state
    current, new, repeat = (state.get(actions.form_key(k), "")
                            for k in ("pw_current", "pw_new", "pw_repeat"))
    for name in ("pw_current", "pw_new", "pw_repeat", "pw_form"):
        actions.reset_form(name)  # passwords are not kept in the widgets
    if not current or not new:
        feedback.flash("error", "Enter your current and new password.")
    elif len(new) < 10:
        feedback.flash("error", "The new password needs at least 10 characters.")
    elif new != repeat:
        feedback.flash("error", "The two new passwords do not match.")
    else:
        actions.request("password", current=current, new=new)


def _change(current: str, new: str) -> None:
    try:
        session.api().change_password(current, new)
    except ApiError as exc:
        if exc.status != 401:
            raise
        feedback.flash("error", exc.message)
        return
    feedback.flash("success", "Your password was changed.")


def render() -> None:
    user = session.require()
    layout.header("Settings", "Your account", refresh=False)
    with st.container(border=True):
        layout.details([("Name", user["full_name"]), ("Email", user["email"]),
                        ("Role", label(user["role"]))])

    st.subheader("Change password")
    with st.form(actions.form_key("pw_form")):
        st.text_input("Current password", type="password", max_chars=128,
                      key=actions.form_key("pw_current"), autocomplete="current-password")
        st.text_input("New password", type="password", max_chars=128,
                      key=actions.form_key("pw_new"), autocomplete="new-password")
        st.text_input("Repeat new password", type="password", max_chars=128,
                      key=actions.form_key("pw_repeat"), autocomplete="new-password")
        st.form_submit_button("Change password", on_click=_submit,
                              disabled=actions.pending("password") is not None)
    actions.run("password", _change, label="Changing your password…")

    st.subheader("Service")
    health = feedback.load(lambda: session.api().health().data, "Checking…")
    if health:
        if health["status"] == "ok":
            st.success("The support service is available.", icon=":material/check_circle:")
        else:
            st.warning("Parts of the support service are unavailable.", icon=":material/warning:")
    st.button("Sign out", icon=":material/logout:", on_click=session.logout, key="settings_logout")
