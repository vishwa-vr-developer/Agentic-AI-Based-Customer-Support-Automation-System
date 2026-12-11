# Gemini Integration

> **Status:** implemented in Phase 3 and unit-tested with mocked API responses.
> **No live Gemini call has been made yet** (no API key configured at the time of writing).
> Model facts below were checked against Google's documentation on 2026-12-07.

## 1. Setup

1. Create an API key at <https://aistudio.google.com/apikey>.
2. Put it in the root `.env` (git-ignored), never in code, docs or chat:
   `GEMINI_API_KEY=<your key>`
3. Verify:

```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest --live -m live
```

Privacy: on Google's unpaid tier, submitted content may be used to improve Google's products.
Use only fictional data there, and review the Gemini API terms before processing real customers.

## 2. Configuration

| Variable | Default | Meaning |
|---|---|---|
| `GEMINI_API_KEY` | none | Required for any call |
| `GEMINI_MODEL` | none | Generation model, e.g. `gemini-3.8-flash` |
| `GEMINI_EMBEDDING_MODEL` | none | `gemini-embedding-2` or `gemini-embedding-001` |
| `GEMINI_TEMPERATURE` | 0.2 | Sent only to models older than 3.5 (see below) |
| `GEMINI_MAX_OUTPUT_TOKENS` | 2048 | Includes thinking tokens |
| `GEMINI_TIMEOUT` | 60 | Seconds per attempt (minimum 10) |
| `GEMINI_MAX_RETRIES` | 3 | Retries after the first attempt |
| `GEMINI_THINKING_LEVEL` | blank | `low`/`medium`/`high`; sent to Gemini 3+ only |
| `EMBEDDING_DIMENSION` | 768 | Must equal the pgvector column (Phase 2 migration) |

**Temperature.** Google deprecated `temperature`, `top_p` and `top_k` for Gemini 3.5 Flash-Lite,
3.6 Flash and newer: they are ignored today and will be rejected by later releases. The services
therefore omit it for those models; behaviour is steered with system instructions instead.

**API.** The services use `generateContent`. Google now calls it legacy (the Interactions API is
the newer one) but states it remains fully supported. It is also what the LangChain integration
used here relies on. `GeminiService` is the only place that would change if you migrate.

## 3. Embeddings and dimension

- Both supported models default to 3072 dimensions; the service requests **768**
  (`output_dimensionality`), matching `document_chunks.embedding vector(768)`. 3072 could not be
  HNSW-indexed by pgvector (limit 2000).
- `gemini-embedding-2`: task is expressed as a text prefix; each text is sent as its own
  `Content` (a plain list would be merged into one vector).
- `gemini-embedding-001`: task is the `task_type` parameter. Google lists a shutdown date of
  May 14, 2028.
- All vectors are L2-normalised.
- **Vectors from different models are not comparable.** Changing `GEMINI_EMBEDDING_MODEL`
  requires re-embedding every chunk. Changing the dimension also requires a new Alembic migration.

Verification status: the 768 value is checked against the model definition, the migration file
and configuration by a unit test. It is **not yet verified** against a live Gemini response or
a live PostgreSQL column.

## 4. Services (`backend/app/services/`)

| Module | Main interface | Notes |
|---|---|---|
| `gemini_client.py` | `get_gemini_client`, `map_gemini_error`, `call_with_retry` | One client per process; the only retry layer |
| `gemini_service.py` | `generate_response`, `generate_structured_response`, `generate_with_context`, `health_check` | Returns `GenerationResult` / `StructuredResult` |
| `embedding_service.py` | `generate_embedding`, `generate_embeddings`, `get_embedding_dimension`, `validate_embedding_dimension` | Batches of 100 |
| `classification_service.py` | `ClassificationService.classify` | 7 intents; drops identifiers not present in the customer's text |
| `sentiment_service.py` | `SentimentService.analyze` | Advisory only; never escalates |
| `response_service.py` | `ResponseService.generate` | Trust-separated context; rejects invented ORD/TRK/PAY/TCK identifiers and, with knowledge passages, unsupplied numbers |
| `langchain_gemini.py` | `get_chat_model`, `get_structured_chat_model`, `GeminiEmbeddings` | For LangGraph and RAG |

Schemas are in `backend/app/schemas/ai.py`.

### Example

```python
from app.core.logging import configure_logging
from app.schemas.ai import ResponseContext, ResponseDomain
from app.services.classification_service import ClassificationService
from app.services.response_service import ResponseService
from app.services.vector_search import search_similar_documents
from app.services.embedding_service import EmbeddingService

configure_logging()

intent = ClassificationService().classify("Where is order ORD-2026-1002?")

context = ResponseContext(verified_data={"order_number": "ORD-2026-1002", "status": "SHIPPED"})
reply = ResponseService().generate("Where is my order?", context, domain=ResponseDomain.ORDER)

# Retrieval (needs PostgreSQL + pgvector and ingested documents; ingestion is Phase 5)
query_vector = EmbeddingService().generate_embedding("What is the return policy?")
hits = search_similar_documents(query_vector, top_k=5, similarity_threshold=0.5)
```

## 5. Prompt architecture (`backend/app/core/prompts/`)

Each template defines role, task, input, output, context handling and safety, plus shared safety
rules. Eight templates: classification, sentiment, general response, order, payment, refund,
knowledge-base QA, escalation summary (the last one is consumed in Phase 4).

Customer text, history and documents are passed in the user turn inside `<data>` blocks with
angle brackets escaped; instructions live only in the system instruction. This reduces prompt
injection risk but does not eliminate it, so the model is never given tools or database access
here, and money-related actions will require deterministic checks and human approval.

## 6. Error handling and logging

| Exception | Cause | Retried |
|---|---|:-:|
| `ConfigurationError` | Missing key or model name | No |
| `GeminiAuthenticationError` | Invalid or unauthorised key | No |
| `GeminiRateLimitError` | 429 | Yes |
| `GeminiQuotaExceededError` | Daily quota used up | No |
| `GeminiTimeoutError` | Timeout, 408, 504 | Yes |
| `GeminiConnectionError` | Network failure | Yes |
| `GeminiServiceUnavailableError` | 5xx | Yes |
| `GeminiModelError` | Unknown model, rejected request | No |
| `GeminiContentBlockedError` | Safety block | No |
| `GeminiResponseValidationError` | Empty or invalid output | Regenerated once if structured |
| `EmbeddingDimensionError` | Wrong vector size | No |

Exception messages are safe to show; provider messages are never copied into them. Logs contain
model, duration, attempts, token counts and error types, never prompts or replies.
`configure_logging()` adds a redaction filter as a second safety net.

Limitations: redaction is pattern-based; statuses, dates and amounts in free-text replies cannot
be verified mechanically.

## 7. Testing

```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest                  # unit + database tests, no API calls
..\.venv\Scripts\python.exe -m pytest --live -m live   # live Gemini calls (uses quota)
```

Integration tests are excluded by default and skip when no key is configured.
