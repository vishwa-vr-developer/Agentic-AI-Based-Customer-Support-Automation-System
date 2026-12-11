# RAG Implementation

> **Status (Phase 5, 2026-12-07):** implemented. Ingestion, pgvector storage and search are
> tested against a real PostgreSQL 18 + pgvector 0.8.7 server (an isolated test cluster).
> Gemini is **mocked** in every test: no real embedding or answer has been produced, and
> retrieval quality on Gemini embeddings is **not yet measured**. The development database
> still lacks pgvector, so nothing has been ingested into it.

## 1. Architecture

```
ingestion  file -> document_processor (validate, extract, clean, chunk)
                -> embedding_manager (Gemini) -> vector_store (document_chunks)

question   Supervisor -> Knowledge Base Agent -> RetrievalService
                           retriever (embed query, pgvector search, threshold)
                           reranker (optional) -> context_builder
           Supervisor -> Response Generation Agent (grounded answer, source check)
```

| Module (`backend/app/rag/`) | Role |
|---|---|
| `config.py`, `schemas.py` | `RAG_*` settings; data contracts and fixed messages |
| `document_loader.py`, `text_cleaner.py`, `chunker.py`, `document_processor.py` | Local processing, no I/O to services |
| `embedding_manager.py` | Phase 3 `EmbeddingService` plus reuse of unchanged vectors |
| `vector_store.py` | Phase 2 tables; search delegates to `services/vector_search.py` |
| `retriever.py`, `reranker.py`, `context_builder.py`, `retrieval_service.py` | Query side |
| `rag_pipeline.py` | `RagPipeline.answer_with_rag(query, filters=None) -> RagAnswer` |
| `ingestion_service.py` | Document lifecycle |
| `evaluation.py` | Metrics and the sample question set |

`answer_with_rag` and the graph use the same retrieval and generation code. In the graph the
two halves run in different agents so that each turn makes **one** generation call.

## 2. Supported files and extraction

| Type | Extraction | Location kept |
|---|---|---|
| PDF | `pypdf`, page by page; empty pages skipped; encrypted or image-only files rejected | page number |
| DOCX | paragraphs and tables in document order | heading path |
| TXT | UTF-8, UTF-16 (with BOM) or Windows-1252 | - |
| Markdown | split at headings; code fences respected | heading path |
| CSV | each row as `column: value` lines | - |

Validation before parsing: extension, size (`RAG_MAX_FILE_MB`), declared MIME type when
given, file signature (PDF header, DOCX container and expanded size), page and chunk limits.
A file with no extractable text raises an error and creates no record. OCR is not supported.

**Cleaning** is conservative: Unicode NFC, normalised line breaks, control and invisible
characters removed, repeated spaces and blank lines collapsed. Numbers, punctuation,
headings and paragraph breaks are kept. Repeated page headers and footers are **not** removed.

## 3. Chunking

LangChain `RecursiveCharacterTextSplitter` on paragraph, line and sentence boundaries,
`RAG_CHUNK_SIZE=1000` and `RAG_CHUNK_OVERLAP=200` characters (starting values, not tuned).
A chunk never crosses a page or heading; its heading is repeated at the top; empty and exact
duplicate chunks are dropped.

JSONB metadata per chunk: `document_id`, `chunk_index`, `document_name`, `source`,
`category`, `page_number`, `section_title`, `file_type`, `document_version`,
`embedding_model`, `content_key`.

## 4. Embeddings

- Model from `GEMINI_EMBEDDING_MODEL` (`gemini-embedding-2`), requested at
  **768 dimensions** to match the `vector(768)` column. Every vector is size-checked before
  use. The match is verified in code and tests; not yet against a live response.
- Batches of 100; retries and rate-limit/quota handling come from the Phase 3 client.
- `content_key` (hash of title and content) lets re-ingestion and replacement reuse vectors.
- Search only compares chunks embedded by the **current** model. After changing models,
  re-ingest (`reingest_document`) or the old chunks are never returned.

## 5. Storage and search

- Tables from Phase 2. Migration `b5a1c9d2e7f3` adds to `knowledge_documents`: `source`,
  `category`, `visibility`, `document_version`, `is_current`, `replaces_document_id`,
  `ingestion_error`.
- Cosine distance (`<=>`) on the HNSW index. **Similarity = 1 - distance**; higher is closer,
  and results below `RAG_SIMILARITY_THRESHOLD` are dropped.
- Always filtered to current, `COMPLETED` documents of the allowed visibility; optional
  category and document-id filters. All values are bound parameters.
- Requires pgvector 0.8+ (`hnsw.iterative_scan`, so filters do not shrink the result list).

### Making PostgreSQL use the index

Benchmarking showed the HNSW index was ignored and every row scanned, for two reasons:
vectors stored out of line made a scan look cheap, and psycopg's prepared statements led to a
generic plan. Fixed with `STORAGE PLAIN` on the embedding column (in the migration) and
`plan_cache_mode = force_custom_plan` for the search transaction; `hnsw.ef_search = 100`.

| 20,000 synthetic chunks, local machine | Median |
|---|---|
| Before | about 120-135 ms |
| After | 11.8 ms |

**Accuracy tradeoff:** HNSW is approximate. On clustered synthetic vectors it returned the
same top 5 as an exact scan (recall 1.00 at `ef_search` 40 and above). On structureless random
vectors, its worst case, recall fell to 0.12. Real embeddings are structured, but recheck recall
with real data as the corpus grows. Small tables are scanned exactly. A restrictive filter may
also lead the planner to an exact scan.

## 6. Reranking and context

- Reranking is off by default (`RAG_RERANKING_ENABLED`). When on, up to three times `top_k`
  candidates are scored 0-3 by Gemini; zeros are dropped. Any failure keeps similarity order.
- Context: best passages first up to `RAG_MAX_CONTEXT_CHUNKS` (5) and
  `RAG_MAX_CONTEXT_CHARS` (12,000); contained duplicates removed; grouped by document in
  reading order. Passages are never cut; those left out are counted and logged.

## 7. Grounded answers and sources

1. No passage above the threshold: a fixed "not found in our help documents" reply. **No model
   is asked.**
2. Passages found: the Phase 3 knowledge prompt, with passages as escaped, untrusted data.
3. Checks on the draft: citations that were not supplied are removed; invented order or
   payment identifiers, and **numbers not present in the supplied material**, reject the
   draft (one regeneration, then a safe failure message).
4. Citation labels are `Document - Section (p. N)`; no paths or ids.

`RagAnswer` holds `answer`, `retrieved_sources`, `cited_sources`, `evidence`
(`HIGH/MODERATE/LOW/NONE`, a heuristic), `retrieval_status`
(`SUCCESS/NO_RELEVANT_DOCUMENTS/FAILED/DISABLED`) and `requires_human_review`.

**Limits of grounding:** wording other than numbers and identifiers is constrained only by the
prompt. A number the customer wrote in the question is accepted in the answer.

## 8. LangGraph integration

`AgentService` gives the Knowledge Base Agent a `RetrievalService` (unless
`RAG_ENABLED=false`). The agent writes `retrieved_documents` and `knowledge_context` to the
state; cited labels reach `AgentResponse.sources`. A retrieval failure escalates to a human.
An unanswered knowledge question gets the "not found" reply; a second one in a row escalates.
Other specialists never call retrieval.

## 9. Document lifecycle

| Operation | Behaviour |
|---|---|
| `ingest` | Extract first, then `PENDING` -> `PROCESSING` -> `COMPLETED`/`FAILED`. Same SHA-256: no new record |
| `replace_document` | New version; the old one serves until the new one is complete, then is kept as history without chunks |
| `reingest_document` | Rebuild from the stored file; old chunks stay until the new set commits |
| `delete_document` | Row and chunks in one transaction, then the stored file |
| `set_visibility` | `PUBLIC` or `INTERNAL`; re-uploading never changes it silently |

`COMPLETED` is set in the same transaction that inserts all chunks. A `PROCESSING` record
abandoned for 15 minutes can be retried. Files are stored as `<document id>.<type>` under
`RAG_STORAGE_DIR` (default `knowledge_base/uploads`, git-ignored).

```powershell
python scripts/ingest_documents.py --samples                 # fictional samples, PUBLIC
python scripts/ingest_documents.py policy.pdf --visibility PUBLIC --category returns
```

## 10. Security

- Only an active `ADMIN` can change the knowledge base (checked against the database). The
  API takes the actor id from the authenticated session ([API.md](API.md)).
- New documents are `INTERNAL`. Customer retrieval searches `PUBLIC` only; searching
  internal documents requires server code to say so. Per-user permissions do not exist yet.
- Uploaded names never become paths; files are only parsed, never executed.
- Document text is data: it is delimited and escaped, and agents take no action from it.
  Prompt injection cannot be ruled out for the wording of an answer.
- Text matching secret patterns (for example `password is ...`) is masked before it reaches
  the model, including inside documents.
- Parsers run in the application process; there is no malware scanning or parsing sandbox.

## 11. Evaluation

`evaluation.py` computes precision@k, recall@k, mean reciprocal rank, hit rate, no-context
accuracy, context relevance, latency, source attribution and completeness over 32 questions
(26 answerable, 6 not) about the sample documents. An optional model judge (faithfulness and answer relevance) is separate; its verdicts are estimates.

```powershell
python scripts/evaluate_rag.py            # needs pgvector, ingested samples and a key
python scripts/evaluate_rag.py --answers
```

No quality figures are quoted because this has not run against Gemini. The script prints the
best similarity per question; use it to set `RAG_SIMILARITY_THRESHOLD`. The default **0.70 is
unverified** and may be too strict or too loose for this model.

## 12. Testing

```powershell
cd backend
pytest                       # database tests skip without pgvector
pytest tests/rag             # see TESTING.md
pytest --live -m live        # live Gemini
```

Tests replace only the Gemini network call. Embeddings are a word-overlap stand-in
(`tests/rag_fakes.py`), which exercises ranking and filtering but says nothing about quality.

## 13. Not implemented

Background
ingestion jobs, OCR, rewriting follow-up questions using conversation history, and per-user
document permissions.
