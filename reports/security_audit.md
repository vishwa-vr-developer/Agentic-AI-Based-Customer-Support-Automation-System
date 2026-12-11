# Security audit (Phase 9)

Date: 2026-12-08. Method: Bandit, pip-audit, 31 security tests in `backend/tests/security/`
(plus authentication and authorization tests in `backend/tests/api/`), and an OWASP-oriented
review of the code. This is a self-review by the developer, not an independent penetration test.

**No confirmed high-severity vulnerability in the application code remains open.** One high item
is open outside the code (S-1) and needs the owner.

## 1. Tool results

| Tool | Result |
|---|---|
| Bandit 1.9.4 (14,658 lines) | 0 high, 1 medium, 10 low |
| pip-audit 2.10.1 | No known vulnerabilities |
| Safety, Semgrep | Not installed, not run |

The medium finding (string-built SQL in migration `b5a1c9d2e7f3`) interpolates two internal
constants only. The low ones are: an unusable placeholder password hash, an empty form default,
an `assert` for type narrowing, non-cryptographic randomness for retry jitter and load data, and
the load tool's subprocess calls with fixed arguments. None was changed.

## 2. Findings fixed in this phase

| ID | Description | Severity | Module | Remediation | Status |
|---|---|---|---|---|---|
| F-1 | A model-written reply could claim an action or completed refund, quote its instructions or repeat a credential | Medium | `services/response_service.py` | Mechanical output guard (`core/output_guard.py`); rejected drafts never reach the customer | Fixed (pattern-based, English) |
| F-2 | A refund eligibility *question* created a refund request (unintended business operation) | Medium | `agents/refund_agent.py` | Separate read-only eligibility operation | Fixed |
| F-3 | Filling the rate limiter with new keys cleared it, unblocking a limited client | Medium | `middleware/rate_limit.py` | Drop only the least-used keys | Fixed |
| F-4 | NUL characters were accepted although PostgreSQL cannot store them | Low | `schemas/api.py`, auth and upload routes | Refused at validation | Fixed |

## 3. Open items

| ID | Description | Severity | Where | Recommended remediation | Status |
|---|---|---|---|---|---|
| S-1 | The local PostgreSQL superuser password is very weak and was shared in a chat | **High** | Your PostgreSQL server | Change it now | **Open, owner** |
| S-2 | `.env` has `BACKEND_HOST=0.0.0.0`, so `python -m app.main` listens on every interface without TLS | Medium | `.env` | Set `127.0.0.1` until deployment | Open, owner |
| S-3 | No TLS in local development | Medium | Deployment | Use the TLS proxy (`--profile https`) | Provided in Phase 10; not yet run |
| S-4 | No logout on the server or token revocation; a stolen token works until it expires (30 minutes by default). Deactivating the user does stop it | Medium | `core/security.py` | Token revocation if required | Open |
| S-5 | Rate limits are per process (a shared sign-in limit for all frontend users was fixed in Phase 10) | Medium | `middleware/` | Shared store before adding workers | Partly fixed |
| S-6 | Prompt injection cannot be ruled out: a message or uploaded document may change the model's wording. It cannot choose tools, identity or approval | Medium | AI layer | Live adversarial testing; keep uploads admin-only | Open, mitigated |
| S-7 | Conversation checkpoints and messages are kept indefinitely | Low | `workflows/checkpointing.py` | Retention policy | Open |
| S-8 | Database connection is not encrypted (acceptable on localhost only) | Low | `.env` | `sslmode=require` for a remote database | Open |
| S-9 | Any approval can be made by any support agent, with no amount limit | Low | Business rules | Per-role limits if policy needs them | Open |

## Phase 10 update (2026-12-08)

The frontend now forwards each browser's address on sign-in, so one user cannot use up the
sign-in limit for everyone (checked: after address A was limited, address B was not). The API
refuses unsafe production settings and, when configured, unknown `Host` headers. Bandit
(medium and above) and pip-audit were rerun with the new scripts. Container and proxy settings
have not been exercised. Current residual risks: [security guide](../docs/SECURITY_GUIDE.md).

## 4. Checked, no change needed

| Area | Result |
|---|---|
| Authentication | Argon2id; JWT with required expiry and issuer and a fixed algorithm list; no default secret |
| Authorization | Every operation has a declared audience (tested); role read from the database per request |
| Ownership | Another customer's records answer `404`; list filters cannot widen the view; privileged request fields are refused |
| Privilege escalation | Tools check the actor again; a forged staff actor is checked against the database |
| SQL injection | Parameterised queries; metacharacters stored as data; a source test forbids string-built SQL |
| Database privileges | The application role is not superuser and cannot create roles or databases |
| CORS | Off by default; no credentials; `*` refused in production |
| Request limits | Body size limit, message length limit, per-user rate limits |
| Uploads | Admin only; extension, MIME and signature checks; size, page, chunk and DOCX expansion limits; generated storage names (no path traversal) |
| AI tool use | The model never selects tools or runs queries; identity comes from the token; chat text cannot approve a refund |
| Human approval | Only stored staff decisions resume a paused workflow |
| Errors | No stack traces, provider text or connection details in responses |
| Secrets | `.env` ignored; source scan finds none; logs redact keys, tokens, passwords and card numbers |
| Frontend | Token kept server-side only; user text escaped; no database or model access |

The folder is not a git repository, so there is no history to scan for committed secrets.
