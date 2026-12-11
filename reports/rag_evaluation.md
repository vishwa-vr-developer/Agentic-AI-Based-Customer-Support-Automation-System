# RAG evaluation (Phase 9)

Date: 2026-12-08. Raw results: [data/rag_offline.json](data/rag_offline.json).

## 1. What was measured

The seven fictional sample documents (32 chunks) are ingested into real PostgreSQL/pgvector and
queried with 32 labelled questions: 26 with a known supporting document and 6 that the documents
cannot answer.

**The embeddings are a lexical stand-in** (hashed words), with similarity threshold 0.2. These
numbers show that the pipeline, metadata and ranking behave correctly. They say **nothing about
retrieval quality with Gemini embeddings**.

## 2. Retrieval results

| Metric | K=1 | K=3 | K=5 |
|---|---|---|---|
| Precision@K | 92.3% | 53.8% | 40.8% |
| Recall@K | 92.3% | 96.2% | 96.2% |
| Hit rate@K | 92.3% | 96.2% | 96.2% |
| Mean reciprocal rank | 0.923 | 0.942 | 0.942 |
| Context relevance (retrieved passages from the expected document) | 92.3% | 73.1% | 69.6% |
| Unanswerable questions that retrieved nothing | 66.7% (4/6) | 66.7% | 66.7% |
| Latency, median / P95 | 6.9 / 10.1 ms | 8.2 / 10.1 ms | 8.2 / 10.3 ms |

Latency is database search plus application code, with no embedding call over the network.
Precision falls as K grows partly because each question has only one expected document.

Misses: "Can the speaker be used in the rain?" (all K) and "How is a cash on delivery order
refunded?" (K=1 only).

For two of the six unanswerable questions, passages were still retrieved. The grounding rules in
generation are then the only protection against a made-up answer, and they are untested with the
real model.

## 3. Answer quality

| Metric | Result |
|---|---|
| Faithfulness | **Not measured** |
| Answer relevance | **Not measured** |

The live test (`python scripts/check.py live`) generates an answer per question and asks Gemini,
as a judge, whether it is supported by the passages and addresses the question. Judge scores are
a model's estimate, not ground truth; read a sample of answers yourself.

What is verified with scripted replies: a figure (days, fees, limits) that is not in the retrieved
text is rejected; with no relevant passage the assistant says it does not know; sources reported
to the customer are checked against what was retrieved.

## 4. Pipeline verification

Tested in `backend/tests/rag/`: PDF, DOCX, TXT, Markdown and CSV ingestion and retrieval;
deduplication, replacement, re-ingestion, deletion and rollback; metadata (including PDF page
numbers); cleaning and chunking; the 768-dimension column matching the embedding service;
visibility and category filters; context building; use inside the LangGraph workflow; refusal of
oversized, mistyped or over-expanding files. A knowledge question embeds the query once.

## 5. Performance

On 10,000 passages the search endpoint made 5 queries and used the vector index. In the load
test, 20 concurrent users got a median of 285 ms and no errors
([performance report](performance_report.md)).

## 6. Remaining risks

- Similarity threshold (0.70 in production settings) and chunk sizes are **not calibrated**.
- HNSW search is approximate; recall on real data has not been checked.
- Instructions hidden in an uploaded document are passed to the model as quoted data. Structural
  protections hold in tests, but the model's wording could still be influenced. Only
  administrators can upload.
