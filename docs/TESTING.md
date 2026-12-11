# Testing and quality checks

Latest results: [reports/final_verification.md](../reports/final_verification.md)
(Phase 9 detail: [test_report.md](../reports/test_report.md)). CI runs these checks:
[CI_CD_GUIDE.md](CI_CD_GUIDE.md); there `REQUIRE_TEST_DATABASE=1` turns database skips into failures.

## 1. Set up

```powershell
.venv\Scripts\Activate.ps1
pip install -r backend/requirements-dev.txt
```

Database tests use `TEST_DATABASE_URL`, whose database name **must end in `_test`**; the suite
refuses to run otherwise. Each test is rolled back. The server needs pgvector
([DATABASE_ARCHITECTURE.md](DATABASE_ARCHITECTURE.md)); without it those tests **skip**, so check
the skip count before trusting a green run (`-rs` prints the reasons).

## 2. Commands

From the repository root:

| Command | Runs |
|---|---|
| `python scripts/check.py unit` | Tests with no database or network |
| `python scripts/check.py integration` | Services, repositories, business rules, failures |
| `python scripts/check.py api` | The FastAPI application |
| `python scripts/check.py agents` | Agents, workflow, checkpoints, approval |
| `python scripts/check.py rag` | Document processing and retrieval |
| `python scripts/check.py evaluation` | Scored agent and retrieval datasets |
| `python scripts/check.py security` | Security tests |
| `python scripts/check.py performance` | Query counts, index use, model calls |
| `python scripts/check.py frontend` | Page tests, then pages against the real API |
| `python scripts/check.py audit` | Bandit and pip-audit |
| `python scripts/check.py lint` | ruff |
| `python scripts/check.py coverage` | Backend tests with coverage |
| `python scripts/check.py all` | Lint, all tests, audit |

Extra arguments are passed to the tool (`python scripts/check.py api -x -vv`). Inside
`backend/`, plain `pytest` also works, and each folder is a marker (`pytest -m "api or rag"`).

## 3. Live Gemini tests

```powershell
python scripts/check.py live
```

Needs `GEMINI_API_KEY` and costs quota (the RAG evaluation alone is about 100 calls). Only
fictional text is sent. Without `--live` the suite blanks the key, so ordinary runs cannot call
Google. Set `EVAL_OUTPUT_DIR` to keep the scores and the generated replies for review.

## 4. Load test

Needs an **empty** database whose name ends in `_perf`, with the vector extension.

```powershell
$env:LOAD_TEST_DATABASE_URL = "postgresql+psycopg://user:password@localhost:5432/support_perf"
python scripts/load_test.py seed
python scripts/load_test.py run --users 20 --seconds 30 --output load.json
python scripts/load_test.py run --scenarios chat --users 60 --model-latency-ms 1000
```

Gemini is replaced by a stand-in, so there is no cost and no model latency. Never point it at a
database with real data.

## 5. Reading the evaluation results

- **Agent scores offline** assume the model classified correctly. They measure routing, not
  Gemini. Judge generalisation by the `holdout` group, never by `paraphrase`.
- **Escalation recall** is the share of cases needing a person that reached one; a miss is worse
  than an unnecessary escalation.
- **RAG scores offline** use a word-matching stand-in for embeddings: useful to catch a broken
  pipeline, not to judge quality.
- **Judge scores** (live) are a model's opinion. Read some answers yourself.
- **Load figures** are for one process on one machine with a stand-in model.

## 6. Adding tests

Put the file in the matching folder under `backend/tests/`; the marker is added automatically.
Shared fakes are in `backend/tests/fixtures/`. Do not tune keyword rules against the holdout
scenarios; add new ones to `paraphrase` instead.
