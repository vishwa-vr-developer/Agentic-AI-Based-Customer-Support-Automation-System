"""Ingestion lifecycle and vector storage on PostgreSQL + pgvector."""

from __future__ import annotations

import io
import sys
from pathlib import Path

import pytest
from docx import Document
from sqlalchemy import select, text

from app.core.exceptions import DocumentExtractionError, DocumentValidationError, KnowledgeAccessError
from app.models import DocumentChunk, DocumentVisibility, IngestionStatus, KnowledgeDocument, UserRole
from app.rag.schemas import Chunk, RetrievalFilters
from app.rag.vector_store import VectorStore
from tests.fixtures import ai_fakes
from tests.fixtures.helpers import make_user
from tests.fixtures.rag_fakes import DIMENSION, KnowledgeBase, embedded_texts, make_pdf

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))
from ingest_documents import SAMPLE_DIR, SAMPLES, ingest_samples  # noqa: E402

PUBLIC = DocumentVisibility.PUBLIC
V1 = b"## Returns\nItems can be returned within 10 days.\n\n## Fees\nPickup is free.\n"
V2 = b"## Returns\nItems can be returned within 15 days.\n\n## Fees\nPickup is free.\n"


def ingest(kb: KnowledgeBase, data: bytes = V1, name: str = "returns.md", **options):
    options.setdefault("visibility", PUBLIC)
    return kb.ingestion.ingest(data, name, actor_id=kb.admin_id, **options)


def documents(kb: KnowledgeBase) -> list[KnowledgeDocument]:
    with kb.factory() as session:
        return list(session.scalars(select(KnowledgeDocument).order_by(KnowledgeDocument.document_version)))


def chunks_of(kb: KnowledgeBase, document_id) -> list[DocumentChunk]:
    with kb.factory() as session:
        return VectorStore().get_document_chunks(session, document_id)


def search(kb: KnowledgeBase, query: str, **filters):
    hits = kb.retrieval(similarity_threshold=0.0).retriever.retrieve(
        query, filters=RetrievalFilters(**filters)
    )
    return [h.chunk_content for h in hits]


def stored_files(kb: KnowledgeBase) -> list[str]:
    return sorted(p.name for p in kb.settings.storage_dir.glob("*"))


# ----------------------------------------------------------------- ingestion
def _docx(*paragraphs: str) -> bytes:
    document = Document()
    for paragraph in paragraphs:
        document.add_paragraph(paragraph)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("name", "data", "question"),
    [
        ("lamps.pdf", make_pdf("Lamp bulbs are replaceable."), "replaceable lamp bulbs"),
        ("kettles.docx", _docx("Kettle filters are descaled monthly."), "descaled kettle filters"),
        ("plugs.txt", b"Smart plugs reset after a ten second press.", "reset smart plugs"),
        ("chargers.md", b"## Chargers\nChargers deliver sixty five watts.\n", "charger watts"),
        ("bags.csv", b"question,answer\nAre bags washable?,Bags are hand washable.\n", "washable bags"),
    ],
)
def test_every_supported_format_is_stored_and_found(knowledge_base, name, data, question):
    result = ingest(knowledge_base, data, name, category="formats")
    assert result.status is IngestionStatus.COMPLETED and result.chunk_count >= 1
    stored = chunks_of(knowledge_base, result.document_id)
    assert all(len(c.embedding) == DIMENSION for c in stored)

    hit = knowledge_base.retrieval(similarity_threshold=0.0).search(question).chunks[0]
    assert hit.document_id == result.document_id and hit.metadata and hit.document_name
    assert (hit.page_number == 1) == name.endswith(".pdf")


def test_schema_dimension_matches_the_embedding_service(knowledge_base):
    with knowledge_base.factory() as session:
        declared = session.scalar(text(
            "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
            "WHERE attrelid = 'document_chunks'::regclass AND attname = 'embedding'"
        ))
    assert declared == f"vector({knowledge_base.embeddings.service.get_embedding_dimension()})"


def test_ingestion_stores_chunks_metadata_and_file(knowledge_base):
    result = ingest(knowledge_base, document_name="Returns", source="upload/returns.md", category="returns")
    assert result.status is IngestionStatus.COMPLETED and result.chunk_count == 2
    [document] = documents(knowledge_base)
    assert document.file_type == "md" and len(document.file_hash) == 64
    assert document.storage_path == f"{document.id}.md"  # generated, not the uploaded name
    assert stored_files(knowledge_base) == [document.storage_path]
    chunk = chunks_of(knowledge_base, document.id)[0]
    assert len(chunk.embedding) == 768
    assert chunk.meta["document_id"] == str(document.id)
    assert chunk.meta["document_name"] == "Returns"
    assert chunk.meta["section_title"] == "Returns"
    assert chunk.meta["source"] == "upload/returns.md"
    assert chunk.meta["document_version"] == 1
    assert chunk.meta["embedding_model"] == "gemini-embedding-2"


def test_identical_content_is_not_ingested_twice(knowledge_base):
    first = ingest(knowledge_base)
    calls = embedded_texts(knowledge_base.client)
    second = ingest(knowledge_base, name="renamed-copy.md")
    assert second.duplicate and second.document_id == first.document_id and second.chunk_count == 2
    assert len(documents(knowledge_base)) == 1
    assert embedded_texts(knowledge_base.client) == calls


def test_embedding_failure_marks_failed_and_can_be_retried(knowledge_base):
    good = knowledge_base.client.models.embed_content.side_effect
    knowledge_base.client.models.embed_content.side_effect = ai_fakes.api_error(
        401, message="secret provider detail"
    )
    failed = ingest(knowledge_base)
    assert failed.status is IngestionStatus.FAILED and failed.chunk_count == 0
    assert "secret provider detail" not in failed.error
    assert documents(knowledge_base)[0].ingestion_status is IngestionStatus.FAILED

    knowledge_base.client.models.embed_content.side_effect = good
    retried = ingest(knowledge_base)
    assert retried.status is IngestionStatus.COMPLETED and retried.document_id == failed.document_id
    assert len(documents(knowledge_base)) == 1 and documents(knowledge_base)[0].ingestion_error is None


def test_invalid_files_leave_nothing_behind(knowledge_base):
    with pytest.raises(DocumentExtractionError):
        ingest(knowledge_base, b"   ", "blank.txt")
    with pytest.raises(DocumentValidationError):
        ingest(knowledge_base, b"data", "x.exe")
    assert documents(knowledge_base) == [] and stored_files(knowledge_base) == []


@pytest.mark.parametrize("role", [UserRole.CUSTOMER, UserRole.SUPPORT_AGENT])
def test_only_administrators_change_the_knowledge_base(knowledge_base, role):
    document = ingest(knowledge_base)
    with knowledge_base.factory() as session:
        actor = make_user(session, role).id
        session.commit()
    service = knowledge_base.ingestion
    for operation in (
        lambda: service.ingest(V2, "a.md", actor_id=actor),
        lambda: service.replace_document(document.document_id, V2, "a.md", actor_id=actor),
        lambda: service.reingest_document(document.document_id, actor_id=actor),
        lambda: service.delete_document(document.document_id, actor_id=actor),
    ):
        with pytest.raises(KnowledgeAccessError):
            operation()
    assert len(documents(knowledge_base)) == 1


# ------------------------------------------------------ versions and deletion
def test_replacement_publishes_a_new_version_and_reuses_embeddings(knowledge_base):
    old = ingest(knowledge_base, source="upload/returns.md")
    new = knowledge_base.ingestion.replace_document(
        old.document_id, V2, "returns.md", actor_id=knowledge_base.admin_id
    )
    assert new.status is IngestionStatus.COMPLETED and new.version == 2
    assert (new.embeddings_generated, new.embeddings_reused) == (1, 1)
    first, second = documents(knowledge_base)
    assert (first.is_current, second.is_current) == (False, True)
    assert second.replaces_document_id == first.id
    assert chunks_of(knowledge_base, first.id) == []
    found = " ".join(search(knowledge_base, "returned within days"))
    assert "15 days" in found and "10 days" not in found


def test_reverting_to_an_old_version_does_not_duplicate(knowledge_base):
    old = ingest(knowledge_base, source="upload/returns.md")
    admin = knowledge_base.admin_id
    new = knowledge_base.ingestion.replace_document(old.document_id, V2, "returns.md", actor_id=admin)
    again = knowledge_base.ingestion.replace_document(new.document_id, V1, "returns.md", actor_id=admin)
    assert again.document_id == old.document_id and again.version == 3
    assert len(documents(knowledge_base)) == 2
    assert sum(d.is_current for d in documents(knowledge_base)) == 1


def test_failed_replacement_keeps_the_old_version_searchable(knowledge_base):
    old = ingest(knowledge_base)
    good = knowledge_base.client.models.embed_content.side_effect
    knowledge_base.client.models.embed_content.side_effect = ai_fakes.api_error(401)
    failed = knowledge_base.ingestion.replace_document(
        old.document_id, V2, "returns.md", actor_id=knowledge_base.admin_id
    )
    assert failed.status is IngestionStatus.FAILED
    knowledge_base.client.models.embed_content.side_effect = good
    assert "10 days" in " ".join(search(knowledge_base, "returned within days"))
    assert [d.is_current for d in documents(knowledge_base) if d.id == old.document_id] == [True]


def test_retrying_a_failed_replacement_supersedes_the_old_version(knowledge_base):
    old = ingest(knowledge_base)  # no source: only the recorded replacement link exists
    good = knowledge_base.client.models.embed_content.side_effect
    knowledge_base.client.models.embed_content.side_effect = ai_fakes.api_error(401)
    knowledge_base.ingestion.replace_document(
        old.document_id, V2, "returns.md", actor_id=knowledge_base.admin_id
    )
    knowledge_base.client.models.embed_content.side_effect = good
    retried = ingest(knowledge_base, V2)
    assert retried.status is IngestionStatus.COMPLETED and retried.version == 2
    assert [d.id for d in documents(knowledge_base) if d.is_current] == [retried.document_id]


def test_visibility_is_reported_and_can_be_changed(knowledge_base):
    first = ingest(knowledge_base, visibility=DocumentVisibility.INTERNAL)
    again = ingest(knowledge_base, visibility=PUBLIC)  # a duplicate never changes visibility silently
    assert again.duplicate and again.visibility is DocumentVisibility.INTERNAL
    assert search(knowledge_base, "returned") == []
    knowledge_base.ingestion.set_visibility(first.document_id, PUBLIC, actor_id=knowledge_base.admin_id)
    assert search(knowledge_base, "returned")


def test_reingestion_reuses_every_unchanged_embedding(knowledge_base):
    result = ingest(knowledge_base)
    again = knowledge_base.ingestion.reingest_document(result.document_id, actor_id=knowledge_base.admin_id)
    assert (again.embeddings_generated, again.embeddings_reused, again.chunk_count) == (0, 2, 2)


def test_database_failure_rolls_back_the_whole_swap(knowledge_base, monkeypatch):
    result = ingest(knowledge_base)
    before = [c.id for c in chunks_of(knowledge_base, result.document_id)]

    def broken_add(self, session, document, chunks, embedded, *, embedding_model):
        bad = [Chunk(0, "a"), Chunk(0, "b")]  # violates the unique (document, index) constraint
        for chunk in bad:
            session.add(DocumentChunk(document_id=document.id, chunk_index=chunk.index,
                                      chunk_content=chunk.content, embedding=embedded.vectors[0]))
        session.flush()

    monkeypatch.setattr(VectorStore, "add_document_chunks", broken_add)
    failed = knowledge_base.ingestion.reingest_document(result.document_id, actor_id=knowledge_base.admin_id)
    assert failed.status is IngestionStatus.FAILED
    assert [c.id for c in chunks_of(knowledge_base, result.document_id)] == before
    assert documents(knowledge_base)[0].ingestion_status is IngestionStatus.COMPLETED


def test_deletion_removes_only_that_document(knowledge_base):
    keep = ingest(knowledge_base)
    drop = ingest(knowledge_base, b"Another policy about shipping.", "shipping.txt")
    knowledge_base.ingestion.delete_document(drop.document_id, actor_id=knowledge_base.admin_id)
    assert [d.id for d in documents(knowledge_base)] == [keep.document_id]
    assert chunks_of(knowledge_base, drop.document_id) == []
    assert len(chunks_of(knowledge_base, keep.document_id)) == 2
    assert stored_files(knowledge_base) == [f"{keep.document_id}.md"]


# -------------------------------------------------------------- vector search
def test_filters_and_internal_visibility(knowledge_base):
    public = ingest(knowledge_base, b"Public warranty terms.", "a.txt", category="warranty")
    ingest(knowledge_base, b"Internal warranty escalation notes.", "b.txt",
           visibility=DocumentVisibility.INTERNAL)
    ingest(knowledge_base, b"Public warranty for bags.", "c.txt", category="bags")
    query = "warranty"
    assert not any("Internal" in c for c in search(knowledge_base, query))
    assert search(knowledge_base, query, category="warranty") == ["Public warranty terms."]
    assert search(knowledge_base, query, document_ids=[public.document_id]) == ["Public warranty terms."]
    staff = search(knowledge_base, query, visibilities=[DocumentVisibility.INTERNAL])
    assert staff == ["Internal warranty escalation notes."]


def test_chunks_from_another_embedding_model_are_not_compared(knowledge_base):
    ingest(knowledge_base)
    knowledge_base.embeddings.service.settings.gemini_embedding_model = "gemini-embedding-2-preview"
    assert search(knowledge_base, "returned within days") == []


def test_vector_index_status(knowledge_base):
    ingest(knowledge_base)
    with knowledge_base.factory() as session:
        status = VectorStore().get_vector_index_status(session)
    assert status.index_exists and status.column_dimension == status.configured_dimension == 768
    assert status.total_chunks == status.searchable_chunks == 2
    assert status.chunks_by_embedding_model == {"gemini-embedding-2": 2}


def test_vectors_are_stored_inline_and_searches_are_planned_with_real_values(knowledge_base):
    """Both are needed for PostgreSQL to use the HNSW index on a large table."""
    ingest(knowledge_base)
    with knowledge_base.factory() as session:
        storage = session.execute(text(
            "SELECT attstorage FROM pg_attribute "
            "WHERE attrelid = 'document_chunks'::regclass AND attname = 'embedding'"
        )).scalar()
        VectorStore().search(session, [1.0] + [0.0] * 767, top_k=1, similarity_threshold=-1.0,
                             filters=RetrievalFilters(), embedding_model="gemini-embedding-2")
        assert session.execute(text("SHOW plan_cache_mode")).scalar() == "force_custom_plan"
        assert session.execute(text("SHOW hnsw.ef_search")).scalar() == "100"
    assert storage == "p"


# ------------------------------------------------------------------- samples
def test_sample_ingestion_is_idempotent_and_versions_edits(knowledge_base, tmp_path):
    folder = tmp_path / "samples"
    folder.mkdir()
    for name in SAMPLES:
        (folder / name).write_bytes((SAMPLE_DIR / name).read_bytes())
    service, admin = knowledge_base.ingestion, knowledge_base.admin_id

    first = ingest_samples(service, admin, folder)
    assert all(r.status is IngestionStatus.COMPLETED and not r.duplicate for r in first)
    calls = embedded_texts(knowledge_base.client)
    second = ingest_samples(service, admin, folder)
    assert all(r.duplicate for r in second)
    assert embedded_texts(knowledge_base.client) == calls
    assert len(documents(knowledge_base)) == 7

    path = folder / "refund_policy.md"
    path.write_text(path.read_text(encoding="utf-8").replace("5 to 7", "4 to 6"), encoding="utf-8")
    third = ingest_samples(service, admin, folder)
    assert [r.version for r in third if not r.duplicate] == [2]
    assert sum(d.is_current for d in documents(knowledge_base)) == 7
