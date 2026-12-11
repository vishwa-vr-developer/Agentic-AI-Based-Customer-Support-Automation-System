"""Validation, extraction, cleaning and chunking (no database, no API)."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from docx import Document
from pydantic import ValidationError

from app.core.exceptions import DocumentExtractionError, DocumentValidationError
from app.rag.chunker import chunk_sections
from app.rag.document_loader import load_document, safe_filename, validate_upload
from app.rag.document_processor import process_document
from app.rag.schemas import FileType, Section
from app.rag.text_cleaner import clean_text
from tests.fixtures.rag_fakes import make_pdf, rag_settings

SAMPLES = Path(__file__).resolve().parents[3] / "knowledge_base" / "sample_documents"


@pytest.fixture
def settings(tmp_path):
    return rag_settings(tmp_path)


def docx_bytes() -> bytes:
    document = Document()
    document.add_heading("Returns", level=1)
    document.add_paragraph("Items can be returned within 10 days.")
    table = document.add_table(rows=2, cols=2)
    for r, row in enumerate((("Item", "Fee"), ("Speaker", "Rs. 79"))):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    document.add_heading("Warranty", level=1)
    document.add_paragraph("Electronics carry 12 months.")
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


# ---------------------------------------------------------------- extraction
def test_pdf_keeps_page_numbers_and_skips_empty_pages():
    sections = load_document(make_pdf("Refunds take 5 days.", "", "Warranty is 12 months."), FileType.PDF)
    assert [s.page_number for s in sections] == [1, 3]
    assert "Refunds take 5 days." in sections[0].text


def test_docx_extracts_headings_paragraphs_and_tables():
    sections = load_document(docx_bytes(), FileType.DOCX)
    assert [s.section_title for s in sections] == ["Returns", "Warranty"]
    assert "Speaker | Rs. 79" in sections[0].text


@pytest.mark.parametrize("data", ["Rs. 79 café".encode(), "Rs. 79 café".encode("utf-16"),
                                  "Rs. 79 café".encode("cp1252"), "Rs. 79 café".encode("utf-8-sig")])
def test_txt_encodings(data):
    assert load_document(data, FileType.TXT)[0].text == "Rs. 79 café"


def test_markdown_preserves_heading_hierarchy_and_ignores_code_fences():
    text = "# Policy\nIntro\n## Fees\n```\n# not a heading\n```\n### Express\nRs. 199\n"
    sections = load_document(text.encode(), FileType.MARKDOWN)
    assert [s.section_title for s in sections] == ["Policy", "Policy > Fees", "Policy > Fees > Express"]
    assert "# not a heading" in sections[1].text


def test_csv_rows_keep_column_names():
    text = load_document(b"product,warranty\nSpeaker,12 months\nBag,6 months\n", FileType.CSV)[0].text
    assert text == "product: Speaker\nwarranty: 12 months\n\nproduct: Bag\nwarranty: 6 months"


# ---------------------------------------------------------------- validation
@pytest.mark.parametrize(
    ("data", "name", "mime"),
    [
        (b"MZ...", "tool.exe", None),
        (b"plain text", "fake.pdf", None),
        (b"plain text", "fake.docx", None),
        (b"\x00\x01binary", "data.txt", None),
        (b"%PDF-1.4", "a.pdf", "image/png"),
        (b"", "empty.txt", None),
    ],
)
def test_invalid_uploads_are_rejected(data, name, mime):
    with pytest.raises(DocumentValidationError):
        validate_upload(data, name, max_bytes=1000, mime_type=mime)


def test_size_limit():
    with pytest.raises(DocumentValidationError, match="limit"):
        validate_upload(b"x" * 11, "a.txt", max_bytes=10)


@pytest.mark.parametrize(
    ("data", "name"),
    [(b"   \n\n  ", "blank.txt"), (b"name,price\n", "header.csv"), (make_pdf(""), "scan.pdf"),
     (b"%PDF-1.4 damaged", "bad.pdf")],
)
def test_documents_without_text_raise_a_meaningful_error(settings, data, name):
    with pytest.raises(DocumentExtractionError):
        process_document(data, name, settings)


@pytest.mark.parametrize("name", ["../../etc/passwd.txt", "..\\..\\windows\\x.txt", "/abs/path/x.txt"])
def test_filenames_are_reduced_to_a_base_name(name):
    assert "/" not in safe_filename(name) and "\\" not in safe_filename(name)


# ------------------------------------------------------- cleaning, chunking
def test_cleaning_normalises_without_changing_content():
    dirty = "Title\r\n\r\n\r\n\r\nFee:  Rs. 1,299.50 (½ off)\x07\n  - non-\nrefundable\u200b"
    assert clean_text(dirty) == "Title\n\nFee: Rs. 1,299.50 (½ off)\n  - non-\nrefundable"


def test_chunks_respect_size_overlap_headings_and_pages():
    text = " ".join(f"Sentence number {i} explains the policy." for i in range(60))
    chunks = chunk_sections(
        [Section(text, page_number=4, section_title="Fees")], chunk_size=300, chunk_overlap=100
    )
    assert len(chunks) > 3
    assert [c.index for c in chunks] == list(range(len(chunks)))
    assert all(len(c.content) <= 300 and c.content.startswith("Fees\n") for c in chunks)
    assert all(c.page_number == 4 and c.section_title == "Fees" for c in chunks)
    first_end = chunks[0].content.split(". ")[-1]
    assert first_end.rstrip(".") in chunks[1].content  # overlap


def test_duplicate_and_empty_chunks_are_dropped():
    sections = [Section("Same text."), Section("Same   text."), Section("---"), Section("Other.")]
    assert [c.content for c in chunk_sections(sections, chunk_size=500, chunk_overlap=0)] == [
        "Same text.", "Other.",
    ]


def test_every_sample_document_processes(settings):
    files = sorted(SAMPLES.iterdir())
    assert len(files) == 7
    for path in files:
        processed = process_document(path.read_bytes(), path.name, settings)
        assert processed.chunks
        assert "SAMPLE DEVELOPMENT DOCUMENT" in " ".join(c.content for c in processed.chunks)


def test_settings_are_validated(tmp_path):
    with pytest.raises(ValidationError):
        rag_settings(tmp_path, chunk_size=400, chunk_overlap=300)
    with pytest.raises(ValidationError):
        rag_settings(tmp_path, similarity_threshold=70)


def test_a_docx_that_unpacks_to_an_unreasonable_size_is_refused(monkeypatch):
    data = docx_bytes()
    monkeypatch.setattr("app.rag.document_loader.MAX_DOCX_UNCOMPRESSED_BYTES", 1000)
    with pytest.raises(DocumentValidationError, match="unreasonable size"):
        validate_upload(data, "bomb.docx", max_bytes=10_000_000)
