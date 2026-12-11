# RAG Architecture

> **Status:** implemented in Phase 5. Details, security, evaluation and limitations:
> [RAG_IMPLEMENTATION.md](RAG_IMPLEMENTATION.md). Diagram: [RAG pipeline](diagrams/03_rag_pipeline.md)

RAG lets the Knowledge Base Agent answer from **company documents** instead of the model's
general knowledge. Embeddings and generation: **Google Gemini**. Storage and search:
**PostgreSQL + pgvector** (the only vector store). Splitting: **LangChain**.

## Ingestion (administrator-triggered)

1. Validate the file (PDF, DOCX, TXT, Markdown, CSV).
2. Extract text, keeping pages or headings.
3. Clean conservatively.
4. Chunk (1000 characters, 200 overlap by default).
5. Embed with Gemini at 768 dimensions.
6. Store in `document_chunks`; mark the document `COMPLETED` in the same transaction.

## Query (per question)

7. Embed the question.
8. Cosine search over current, completed, `PUBLIC` documents (HNSW).
9. Drop results below the similarity threshold; optionally rerank.
10. Build a bounded context with source labels.
11. Generate an answer from that context only; without context, say it was not found.
12. Return the answer with checked source references.

## Design notes

- The Knowledge Base Agent is the only agent that calls the retriever.
- The embedding column is `vector(768)`. Changing the dimension needs a migration and
  re-ingestion; changing the model needs re-ingestion.
- Document text is passed to the model as delimited data, never as instructions.
