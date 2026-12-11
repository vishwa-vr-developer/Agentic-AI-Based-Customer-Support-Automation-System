"""Knowledge-base documents. Ingestion and search happen in the backend."""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any

import streamlit as st

from api.endpoints import SupportApi
from auth import session
from components import actions, feedback, layout, tables
from config import Settings
from utils import data
from utils.constants import ADMIN, STAFF
from utils.format import escape, escape_block, label, when

CONFIRM = "delete_confirm"
RESULTS = "kb_results"


def upload_problem(name: str, size: int, settings: Settings) -> str | None:
    """A quick check before sending; the backend validates the file again."""
    suffix = PurePosixPath(name).suffix.lower().lstrip(".")
    suffix = "md" if suffix == "markdown" else suffix
    if suffix not in settings.upload_types:
        return f"Allowed file types: {', '.join(settings.upload_types)}."
    if size == 0:
        return "The file is empty."
    if size > settings.max_upload_mb * 1024 * 1024:
        return f"The file is larger than {settings.max_upload_mb} MB."
    return None


def _queue_upload() -> None:
    state = st.session_state
    file = state.get(actions.form_key("kb_file"))
    if file is None:
        feedback.flash("error", "Choose a file to upload.")
        return
    problem = upload_problem(file.name, file.size, session.api().settings)
    if problem:
        feedback.flash("error", problem)
        return
    fields = {"visibility": state[actions.form_key("kb_visibility")]}
    for field, key in (("document_name", "kb_name"), ("category", "kb_category")):
        value = (state.get(actions.form_key(key)) or "").strip()
        if value:
            fields[field] = value
    actions.request("upload", filename=file.name, content=file.getvalue(),
                    content_type=file.type or "application/octet-stream", fields=fields)


def _upload(filename: str, content: bytes, content_type: str, fields: dict[str, str]) -> None:
    reply = session.api().upload_document(filename, content, content_type, fields)
    result = reply.data
    passages = f"{result['chunk_count']} passage{'' if result['chunk_count'] == 1 else 's'}"
    feedback.flash(
        "info" if result["duplicate"] else "success",
        f"{reply.message}: {result['document_name']} ({passages}, {label(result['status']).lower()}).",
    )
    for name in ("kb_file", "kb_name", "kb_category", "kb_visibility", "kb_upload"):
        actions.reset_form(name)


def _ask_delete(document_id: str) -> None:
    st.session_state[CONFIRM] = document_id


def _confirm_delete(document_id: str, name: str) -> None:
    st.session_state.pop(CONFIRM, None)
    actions.request("delete", document_id=document_id, name=name)


def _delete(document_id: str, name: str) -> None:
    session.api().delete_document(document_id)
    st.session_state.pop(RESULTS, None)
    feedback.flash("success", f"{name} was deleted.")


def _documents(api: SupportApi, *, admin: bool) -> None:
    name_filter = st.text_input("Filter by name", key="kb_filter")
    include_history = st.checkbox("Include replaced versions", key="kb_history")
    loaded = feedback.load(lambda: data.cached(
        ("documents", include_history),
        lambda: data.fetch_all(api.documents, include_history=include_history),
    ))
    if loaded is None:
        return
    documents, total = loaded
    words = name_filter.lower()
    shown = [
        d for d in documents
        if words in d["document_name"].lower() or words in d["original_filename"].lower()
    ]
    if not shown:
        layout.empty("No documents match." if documents else "The knowledge base is empty.",
                     ":material/description:")
        return
    st.caption(f"{len(shown)} of {total} documents")
    tables.table([
        {"Name": d["document_name"], "Type": d["file_type"], "Status": label(d["status"]),
         "Visibility": label(d["visibility"]), "Category": d["category"] or "",
         "Version": d["version"], "Passages": d["chunk_count"], "Uploaded": when(d["created_at"])}
        for d in shown
    ], status_columns=["Status", "Visibility"])

    chosen = tables.choose("Document details", {
        d["document_id"]: f"{d['document_name']} (v{d['version']})" for d in shown
    }, "kb_choice")
    if not chosen:
        return
    document = next(d for d in shown if d["document_id"] == chosen)
    with st.container(border=True):
        st.markdown(f"{layout.badge(document['status'])} {layout.badge(document['visibility'])}")
        layout.details([
            ("Document ID", document["document_id"]),
            ("File", document["original_filename"]),
            ("Category", document["category"] or "None"),
            ("Version", document["version"]),
            ("Current version", "Yes" if document["is_current"] else "No"),
            ("Passages", document["chunk_count"]),
            ("Uploaded", when(document["created_at"])),
        ])
        if document["error"]:
            st.error(escape(document["error"]), icon=":material/error:")
    if not admin:
        return
    busy = actions.pending("delete") is not None
    if st.session_state.get(CONFIRM) == chosen:
        st.warning(escape(f"Delete {document['document_name']} and all its passages? "
                          "This cannot be undone."), icon=":material/warning:")
        yes, no = st.columns(2)
        yes.button("Yes, delete", type="primary", on_click=_confirm_delete, key="delete_yes",
                   args=(chosen, document["document_name"]), disabled=busy, width="stretch")
        no.button("Cancel", on_click=st.session_state.pop, args=(CONFIRM, None), key="delete_no",
                  width="stretch")
    else:
        st.button("Delete document", icon=":material/delete:", on_click=_ask_delete, args=(chosen,),
                  key="delete", disabled=busy)


def _search(api: SupportApi) -> None:
    with st.form("kb_search"):
        query = st.text_input("Search the passages the assistant uses", max_chars=2000, key="kb_query")
        category = st.text_input("Category (optional)", max_chars=100, key="kb_search_category")
        internal = st.checkbox("Also search internal documents", key="kb_internal")
        submitted = st.form_submit_button("Search", type="primary")
    if submitted:
        st.session_state.pop(RESULTS, None)
        if not query.strip():
            st.error("Enter something to search for.")
        else:
            reply = feedback.load(lambda: api.search_documents(
                query.strip(), include_internal=internal, category=category.strip() or None
            ), "Searching…")
            if reply is not None:
                st.session_state[RESULTS] = reply.data["results"]
    results: list[dict[str, Any]] | None = st.session_state.get(RESULTS)
    if results == []:
        layout.empty("No passage is similar enough to this search.", ":material/search_off:")
    for hit in results or []:
        with st.container(border=True):
            st.markdown(f"**{escape(hit['source'])}**")
            st.caption(f"Similarity {hit['similarity']:.2f}")
            st.markdown(escape_block(hit["content"]))


def _upload_form(settings: Settings) -> None:
    with st.form(actions.form_key("kb_upload")):
        st.file_uploader(
            f"File ({', '.join(settings.upload_types)}; up to {settings.max_upload_mb} MB)",
            type=list(settings.upload_types), key=actions.form_key("kb_file"),
        )
        st.text_input("Document name (optional)", max_chars=255, key=actions.form_key("kb_name"))
        st.text_input("Category (optional)", max_chars=100, key=actions.form_key("kb_category"))
        st.selectbox("Visibility", ["INTERNAL", "PUBLIC"], format_func=label,
                     help="Only public documents are used to answer customers.",
                     key=actions.form_key("kb_visibility"))
        st.form_submit_button("Upload", type="primary", on_click=_queue_upload,
                              disabled=actions.pending("upload") is not None)


def render() -> None:
    user = session.require(*STAFF)
    admin = user["role"] == ADMIN
    layout.header("Knowledge Base", "Company documents behind the assistant's answers")
    api = session.api()
    tabs = st.tabs(["Documents", "Search", *(["Upload"] if admin else [])], key="kb_tabs")
    with tabs[0]:
        _documents(api, admin=admin)
    with tabs[1]:
        _search(api)
    if admin:
        with tabs[2]:
            _upload_form(api.settings)
            actions.run("upload", _upload, label="Uploading and processing the document…")
    actions.run("delete", _delete, label="Deleting…")
