"""Splits sections into overlapping chunks on paragraph and sentence boundaries."""

from __future__ import annotations

from collections.abc import Sequence

from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.rag.schemas import Chunk, Section

SEPARATORS = ["\n\n", "\n", ". ", "? ", "! ", "; ", " ", ""]
MAX_HEADING_CHARS = 150


def chunk_sections(
    sections: Sequence[Section], *, chunk_size: int, chunk_overlap: int
) -> list[Chunk]:
    """Chunk each section separately, so a chunk never spans two pages or headings.

    The heading is repeated at the top of each of its chunks, and exact duplicates are
    dropped. ``chunk_size`` includes the heading.
    """
    chunks: list[Chunk] = []
    seen: set[str] = set()
    for section in sections:
        heading = (section.section_title or "")[-MAX_HEADING_CHARS:]
        budget = max(chunk_size - len(heading) - 1, chunk_size // 2) if heading else chunk_size
        splitter = RecursiveCharacterTextSplitter(
            chunk_size=budget,
            chunk_overlap=min(chunk_overlap, budget // 2),
            separators=SEPARATORS,
            keep_separator="end",
        )
        for piece in splitter.split_text(section.text):
            piece = piece.strip()
            if not any(c.isalnum() for c in piece):
                continue
            content = f"{heading}\n{piece}" if heading else piece
            key = " ".join(content.split()).casefold()
            if key in seen:
                continue
            seen.add(key)
            chunks.append(Chunk(len(chunks), content, section.page_number, section.section_title))
    return chunks
