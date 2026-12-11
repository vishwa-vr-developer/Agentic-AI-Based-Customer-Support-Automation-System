"""Knowledge-base endpoints: upload validation, listing, search and deletion."""

from __future__ import annotations

import uuid

from app.models import DocumentChunk, KnowledgeDocument
from tests.fixtures.api_fakes import Api

DOCUMENT = b"# Warranty\n\nSpeakers carry a one year warranty against manufacturing defects."


def upload(api: Api, name: str = "warranty.md", data: bytes = DOCUMENT, kind: str = "text/markdown", **form):
    return api.post("/knowledge-base/documents", api.admin, files={"file": (name, data, kind)}, data=form)


def test_upload_list_search_delete(api: Api):
    created = api.data(upload(api, category="warranty", visibility="INTERNAL"), 201)
    assert created["status"] == "COMPLETED" and created["chunk_count"] >= 1
    document = created["document_id"]
    assert api.data(upload(api), 200)["duplicate"] is True

    listing = api.get("/knowledge-base/documents", api.agent)
    items = api.data(listing)["items"]
    assert [d["document_id"] for d in items] == [document]
    assert "storage_path" not in listing.text and "file_hash" not in listing.text
    one = api.data(api.get(f"/knowledge-base/documents/{document}", api.agent))
    assert one["category"] == "warranty" and one["uploaded_by"] == str(api.shop.admin.id)

    query = {"query": "speakers warranty manufacturing defects"}
    assert api.data(api.post("/knowledge-base/search", api.agent, json=query))["results"] == []
    found = api.data(api.post("/knowledge-base/search", api.agent, json=query | {"include_internal": True}))
    assert found["results"][0]["document_id"] == document

    url = f"/api/v1/knowledge-base/documents/{document}"
    api.data(api.client.delete(url, headers=api.admin))
    assert api.client.get(url, headers=api.admin).status_code == 404
    assert api.client.delete(url, headers=api.admin).status_code == 404
    assert not api.shop.query(DocumentChunk, document_id=uuid.UUID(document))
    assert not list((api.container.rag_settings.storage_dir).glob("*"))


def test_unsafe_or_invalid_uploads_are_rejected(api: Api):
    assert upload(api, "run.exe", b"MZ....", "application/octet-stream").status_code == 415
    assert upload(api, "noextension", b"text", "text/plain").status_code == 415
    assert upload(api, "empty.txt", b"", "text/plain").status_code == 422
    assert upload(api, "fake.pdf", b"not a pdf at all", "application/pdf").status_code == 422
    assert upload(api, "binary.txt", b"\x00\x01\x02", "text/plain").status_code == 422
    assert upload(api, "mismatch.md", DOCUMENT, "image/png").status_code == 422
    too_big = upload(api, "big.txt", b"a " * 600_000, "text/plain")  # limit in tests: 1 MB
    assert too_big.status_code == 413 and too_big.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert upload(api, visibility="EVERYONE").status_code == 422
    assert not api.shop.query(KnowledgeDocument)


def test_allowed_types_are_configurable(api_factory):
    api = api_factory(upload_allowed_types="pdf")
    response = upload(api)
    assert response.status_code == 415 and "pdf" in response.json()["message"]


def test_a_path_in_the_filename_is_ignored(api: Api):
    created = api.data(upload(api, "../../../etc/passwd.txt", b"harmless text", "text/plain"), 201)
    stored = api.shop.query(KnowledgeDocument, id=uuid.UUID(created["document_id"]))[0]
    assert stored.original_filename == "passwd.txt"
    assert stored.storage_path == f"{stored.id}.txt"  # server-generated


def test_ingestion_failure_is_reported_safely(api: Api, monkeypatch):
    from app.core.exceptions import GeminiServiceUnavailableError

    def unavailable(*args, **kwargs):
        raise GeminiServiceUnavailableError()

    monkeypatch.setattr(api.container.ingestion().embeddings, "embed_chunks", unavailable)
    response = upload(api)
    assert response.status_code == 502 and response.json()["error"]["code"] == "INGESTION_FAILED"
    assert response.json()["error"]["details"]["document_id"]


def test_configuration_details_are_not_returned_or_stored(api: Api, monkeypatch):
    from app.core.exceptions import ConfigurationError

    def unconfigured(*args, **kwargs):
        raise ConfigurationError("SOME_SECRET_SETTING is not set; add it to .env")

    monkeypatch.setattr(api.container.ingestion().embeddings, "embed_chunks", unconfigured)
    response = upload(api)
    assert response.status_code == 502 and "SOME_SECRET_SETTING" not in response.text
    stored = api.shop.query(KnowledgeDocument)[0]
    assert stored.ingestion_error == "The AI service is not configured on the server"
