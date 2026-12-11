# Final verification (Phase 10)

Date: 2026-12-08. Machine: Windows 11, Python 3.13.17, PostgreSQL 18 with pgvector 0.8.7 on a
separate, throwaway server. **Docker, WSL and Nginx are not installed**, there is no Gemini key,
no GitHub repository and no hosting.

Statuses: **Verified** (implemented and tested here), **Not fully verified** (implemented, only
partly or indirectly tested), **External** (needs credentials, infrastructure or a decision).

## 1. End-to-end checks

| # | Check | Status | Evidence or gap |
|---|---|---|---|
| 1 | Docker images build | Not fully verified | Never built. The files each image copies were assembled separately and run with only the runtime dependencies, installed from the pinned versions |
| 2 | Compose configuration valid | Not fully verified | Valid against the Compose JSON schema; `docker compose config` not run |
| 3 | PostgreSQL starts, first-time setup | Not fully verified | The init script ran with native `psql` (creates a non-superuser role, database, extension; safe to repeat); the container was not started |
| 4 | pgvector available | Verified | Native server; the container image was not pulled |
| 5 | Migrations apply safely | Verified | Empty database to head, repeat run changes nothing, restored database |
| 6 | FastAPI starts | Verified | `APP_ENV=production`, secrets from files, the image's uvicorn options; unsafe settings and a missing secret file stop it |
| 7 | Streamlit starts | Verified | From the image's file set and dependencies |
| 8 | Authentication | Verified | Tests, smoke test, browser |
| 9 | Customer and admin permissions | Verified | Tests, smoke test, browser |
| 10 | Chat | Verified without a real model | With no key it escalates and stores history; with a stand-in model it answers |
| 11 | Gemini with real credentials | **External** | No key; 15 live tests not run |
| 12 | LangGraph routing | Verified without a real model | Agent and workflow tests |
| 13 | RAG retrieval | Verified without real embeddings | Stand-in embeddings on real pgvector |
| 14 | Customer, order and payment tools | Verified | Tests, smoke test |
| 15 | Refund workflow | Verified | Tests, smoke test (request, then staff rejection) |
| 16 | Human approval and resume | Verified without a real model | Tests and browser; the production-mode smoke test has no paused conversation |
| 17 | Ticket management | Verified | Tests, smoke test, browser |
| 18 | Knowledge ingestion | Verified without real embeddings | Tests and browser |
| 19 | History persists | Verified | Restart tests; read back from a restored database |
| 20 | Backup and isolated restore | Verified natively | See section 3; the `--compose` mode was not run |
| 21 | Health checks | Not fully verified | Endpoints verified; container health checks never run |
| 22 | No secrets exposed | Not fully verified | Production-mode logs held no password, key, email, message text or token; API docs off. Images and proxy not inspected |

## 2. Automated tests

| Run | Result |
|---|---|
| Clean copy without `.env`, as CI does (non-superuser role, database required) | Backend 648 passed, 0 skipped, 15 live deselected; frontend 83 passed |
| Developer environment (server without pgvector) | Backend 326 passed, 322 skipped, 15 deselected; frontend 83 passed |
| Browser (Microsoft Edge) | 21/21 with a stand-in model, 19/19 with the unmodified backend and no key |
| ruff | Passed |
| `ruff format --check` | **196 files differ**; not applied (see [CI guide](../docs/CI_CD_GUIDE.md)) |
| Bandit (medium and above), pip-audit | No findings; no known vulnerabilities |

Not rerun in this phase: coverage (95% in Phase 9) and the load test.

## 3. Deployment rehearsal (native, production settings)

- Smoke test with `--write`: 12 passed.
- Sign-in limit: after one forwarded address was limited, another was not; an unknown `Host` got
  400.
- Backup, then `verify`: 21 tables, 243 rows, 5 embeddings, counts matching.
- Restore into a new database and onto a freshly initialised one; restore over data refused;
  damaged file detected.
- Checksums of embeddings, checkpoints, messages and audit rows identical after restore; the API
  served the restored database (9 smoke checks).

## 4. Never executed

- Anything with Docker: image build, Compose stack, container networking, volumes, restarts,
  graceful shutdown.
- Nginx configuration (not even `nginx -t`), TLS, certificate issue and renewal hook.
- Both GitHub workflows. actionlint and hadolint were not run: the permission system of the
  session blocked running the downloaded checking tools.
- Linux, and Python 3.11 (CI covers both once it runs).
- Any deployment.

The first CI run is the real test of the container files. Expect to correct something.

## 5. Readiness

| Target | Verdict |
|---|---|
| Local development | Ready once pgvector, `SECRET_KEY` and passwords are set up |
| Local Docker | Not fully verified: run CI or the [Docker guide](../docs/DOCKER_GUIDE.md) steps first |
| Server or cloud | Not ready to claim: needs the above, a host, a domain, certificates and a Gemini key |
| Real customers | No. See the [checklist](../docs/DEPLOYMENT.md#1-before-real-customers) |
