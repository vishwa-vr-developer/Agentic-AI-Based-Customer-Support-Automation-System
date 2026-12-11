"""Upload validation and text extraction for PDF, DOCX, TXT, Markdown and CSV.

Files are parsed from memory and never executed, opened by another program or used to
build file-system paths.
"""

from __future__ import annotations

import codecs
import csv
import io
import logging
import re
import zipfile
from pathlib import PurePosixPath

from docx import Document as DocxDocument
from docx.table import Table
from pypdf import PdfReader

from app.core.exceptions import DocumentExtractionError, DocumentValidationError
from app.rag.schemas import FileType, Section

logger = logging.getLogger(__name__)

EXTENSIONS: dict[str, FileType] = {
    ".pdf": FileType.PDF,
    ".docx": FileType.DOCX,
    ".txt": FileType.TXT,
    ".md": FileType.MARKDOWN,
    ".markdown": FileType.MARKDOWN,
    ".csv": FileType.CSV,
}
_TEXT_MIME = {"text/plain", "application/octet-stream"}
MIME_TYPES: dict[FileType, set[str]] = {
    FileType.PDF: {"application/pdf"},
    FileType.DOCX: {"application/vnd.openxmlformats-officedocument.wordprocessingml.document"},
    FileType.TXT: _TEXT_MIME,
    FileType.MARKDOWN: _TEXT_MIME | {"text/markdown", "text/x-markdown"},
    FileType.CSV: _TEXT_MIME | {"text/csv", "application/csv", "application/vnd.ms-excel"},
}
MAX_DOCX_UNCOMPRESSED_BYTES = 200 * 1024 * 1024
_MD_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")


def safe_filename(filename: str) -> str:
    """The base name only, without control characters; used for display and metadata."""
    name = PurePosixPath(filename.replace("\\", "/")).name
    name = "".join(c for c in name if c.isprintable()).strip()
    if not name or name in {".", ".."}:
        raise DocumentValidationError("The file needs a name")
    return name[-255:]


def validate_upload(
    data: bytes, filename: str, *, max_bytes: int, mime_type: str | None = None
) -> FileType:
    """Check extension, size, declared MIME type and file signature."""
    extension = PurePosixPath(safe_filename(filename)).suffix.lower()
    file_type = EXTENSIONS.get(extension)
    if file_type is None:
        raise DocumentValidationError(
            f"Unsupported file type; allowed: {', '.join(sorted(EXTENSIONS))}"
        )
    if not data:
        raise DocumentValidationError("The file is empty")
    if len(data) > max_bytes:
        raise DocumentValidationError(f"The file exceeds the {max_bytes // (1024 * 1024)} MB limit")
    if mime_type and mime_type.split(";")[0].strip().lower() not in MIME_TYPES[file_type]:
        raise DocumentValidationError("The declared content type does not match the file extension")

    if file_type is FileType.PDF:
        if not data.startswith(b"%PDF-"):
            raise DocumentValidationError("The file is not a PDF")
    elif file_type is FileType.DOCX:
        _check_docx_container(data)
    else:
        decode_text(data)
    return file_type


def _check_docx_container(data: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if "word/document.xml" not in archive.namelist():
                raise DocumentValidationError("The file is not a Word document")
            if sum(item.file_size for item in archive.infolist()) > MAX_DOCX_UNCOMPRESSED_BYTES:
                raise DocumentValidationError("The document expands to an unreasonable size")
    except zipfile.BadZipFile as exc:
        raise DocumentValidationError("The file is not a Word document") from exc


def decode_text(data: bytes) -> str:
    """UTF-8 (with or without BOM) or UTF-16 with BOM, falling back to Windows-1252."""
    try:
        if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            return data.decode("utf-16")
        if b"\x00" in data:
            raise DocumentValidationError("The file looks binary, not text")
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError:
            return data.decode("cp1252")
    except UnicodeDecodeError as exc:
        raise DocumentValidationError("The text encoding is not supported") from exc


def load_document(data: bytes, file_type: FileType, *, max_pages: int = 500) -> list[Section]:
    """Extract text as sections that keep page numbers or headings."""
    try:
        if file_type is FileType.PDF:
            sections = _load_pdf(data, max_pages)
        elif file_type is FileType.DOCX:
            sections = _load_docx(data)
        elif file_type is FileType.MARKDOWN:
            sections = _load_markdown(decode_text(data))
        elif file_type is FileType.CSV:
            sections = _load_csv(decode_text(data))
        else:
            sections = [Section(decode_text(data))]
    except DocumentValidationError:
        raise
    except Exception as exc:  # parser libraries raise many types for damaged files
        logger.warning("Extraction failed for a %s file: %s", file_type.value, type(exc).__name__)
        raise DocumentExtractionError(f"The {file_type.value} file could not be read") from exc

    sections = [s for s in sections if s.text.strip()]
    if not sections:
        hint = " Scanned (image-only) PDFs are not supported." if file_type is FileType.PDF else ""
        raise DocumentExtractionError(f"No extractable text was found.{hint}")
    return sections


def _load_pdf(data: bytes, max_pages: int) -> list[Section]:
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted and not reader.decrypt(""):
        raise DocumentExtractionError("The PDF is password protected")
    if len(reader.pages) > max_pages:
        raise DocumentValidationError(f"The PDF has more than {max_pages} pages")
    sections = []
    for number, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        if text.strip():
            sections.append(Section(text, page_number=number))
        else:
            logger.info("PDF page %d has no extractable text", number)
    return sections


class _Outline:
    """Collects body text under the current heading path."""

    def __init__(self) -> None:
        self.sections: list[Section] = []
        self._path: list[tuple[int, str]] = []
        self._lines: list[str] = []

    def heading(self, level: int, title: str) -> None:
        self.flush()
        self._path = [(lvl, t) for lvl, t in self._path if lvl < level]
        if title:
            self._path.append((level, title))

    def add(self, line: str) -> None:
        self._lines.append(line)

    def flush(self) -> None:
        text = "\n".join(self._lines).strip()
        if text:
            title = " > ".join(t for _, t in self._path) or None
            self.sections.append(Section(text, section_title=title))
        self._lines = []


def _load_markdown(text: str) -> list[Section]:
    outline, in_code = _Outline(), False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_code = not in_code
        match = None if in_code else _MD_HEADING.match(line)
        if match:
            outline.heading(len(match.group(1)), match.group(2))
        else:
            outline.add(line)
    outline.flush()
    return outline.sections


def _load_docx(data: bytes) -> list[Section]:
    outline = _Outline()
    for block in DocxDocument(io.BytesIO(data)).iter_inner_content():
        if isinstance(block, Table):
            rows = []
            for row in block.rows:
                cells: list[str] = []
                previous = None
                for cell in row.cells:
                    if cell._tc is not previous:  # merged cells repeat
                        cells.append(cell.text.strip())
                    previous = cell._tc
                rows.append(" | ".join(cells))
            outline.add("\n".join(rows) + "\n")
            continue
        style = (block.style.name if block.style is not None else "") or ""
        if style.startswith("Heading") or style == "Title":
            level = int(style.split()[-1]) if style.split()[-1].isdigit() else 0
            outline.heading(level, block.text.strip())
        else:
            outline.add(block.text + "\n")
    outline.flush()
    return outline.sections


def _load_csv(text: str) -> list[Section]:
    try:
        dialect: type[csv.Dialect] | csv.Dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    header = [h.strip() for h in next(reader, [])]
    if not any(header):
        raise DocumentExtractionError("The CSV file has no header row")
    rows = []
    for row in reader:
        pairs = [
            f"{header[i] if i < len(header) and header[i] else f'column {i + 1}'}: {value.strip()}"
            for i, value in enumerate(row)
            if value.strip()
        ]
        if pairs:
            rows.append("\n".join(pairs))
    return [Section("\n\n".join(rows))]
