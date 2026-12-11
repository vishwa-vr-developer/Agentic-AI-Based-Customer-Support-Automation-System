"""Selects and orders the passages given to the model, within configured limits."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from app.rag.schemas import RetrievedChunk
from app.schemas.ai import KnowledgeSnippet

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BuiltContext:
    chunks: list[RetrievedChunk]  # grouped by document, in reading order
    duplicates_removed: int = 0
    over_budget: int = 0  # relevant passages left out because of the limits

    def snippets(self) -> list[KnowledgeSnippet]:
        return [KnowledgeSnippet(source=c.label, content=c.chunk_content) for c in self.chunks]


def _normalise(text: str) -> str:
    return " ".join(text.split()).casefold()


def build_context(chunks: list[RetrievedChunk], *, max_chunks: int, max_chars: int) -> BuiltContext:
    """Keep the best-ranked passages that fit.

    ``chunks`` must be ordered best first. Passages contained in an already selected one
    are dropped. Passages are never cut in the middle; whatever is left out is counted.
    """
    selected: list[RetrievedChunk] = []
    texts: list[str] = []
    duplicates = over_budget = used = 0
    for chunk in chunks:
        text = _normalise(chunk.chunk_content)
        if any(text in other for other in texts):
            duplicates += 1
            continue
        size = len(chunk.chunk_content)
        if len(selected) >= max_chunks or (selected and used + size > max_chars):
            over_budget += 1
            continue
        selected.append(chunk)
        texts.append(text)
        used += size
    if over_budget:
        logger.info("context limit reached: %d relevant passage(s) not included", over_budget)

    order = {c.document_id: rank for rank, c in reversed(list(enumerate(selected)))}
    selected.sort(key=lambda c: (order[c.document_id], c.chunk_index))
    return BuiltContext(selected, duplicates, over_budget)
