# Environment setup

## 1. Which file

| Situation | File | `APP_ENV` |
|---|---|---|
| Local development | `.env` (from `.env.example`) | `development` |
| Tests | `.env`: `TEST_DATABASE_URL`, name ending `_test` | any |
| Docker Compose | `.env.production` + `secrets/` | `production` |

Real files are git-ignored. Never reuse a development password or key in production.

## 2. Secrets

| Secret | Compose file | Purpose |
|---|---|---|
| `postgres_password` | `secrets/postgres_password` | Database superuser (setup and restore only) |
| `app_db_password` | `secrets/app_db_password` | The application's role |
| `secret_key` | `secrets/secret_key` | Signs access tokens |
| `gemini_api_key` | `secrets/gemini_api_key` | Google Gemini |

`python scripts/init_secrets.py` creates missing files and never changes existing ones. Keep
`secrets/` out of backups that others can read. Outside Compose, any of `SECRET_KEY`,
`GEMINI_API_KEY`, `DATABASE_URL`, `DB_PASSWORD` can be given as `<NAME>_FILE=/path`, which
suits cloud secret stores that mount files.

**Rotation.** `secret_key`: replace the file and `up -d --force-recreate backend`; everyone signs
in again. `gemini_api_key`: same. Database passwords: run `ALTER ROLE ... PASSWORD` in the
database first, then replace the file and recreate the services.

## 3. Settings

`.env.production.example` lists the production settings with comments; `.env.example` lists every
optional one.

| Group | Variables |
|---|---|
| Stack (Compose only) | `STACK_SERVER_NAME`, `STACK_DB_NAME`, `STACK_DB_USER`, `STACK_*_PORT`, `STACK_TLS_DIR`, `STACK_ACME_DIR`, `STACK_SECRETS_DIR`, `STACK_IMAGE_TAG` |
| Application | `APP_ENV`, `DEBUG`, `LOG_LEVEL`, `LOG_FORMAT`, `API_DOCS_ENABLED` |
| Database | `DATABASE_URL`, or `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`; `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT`, `DB_POOL_RECYCLE`, `DB_CONNECT_TIMEOUT`, `EMBEDDING_DIMENSION` |
| Gemini | `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_EMBEDDING_MODEL`, `GEMINI_TIMEOUT`, `GEMINI_MAX_RETRIES` |
| Sign-in | `SECRET_KEY`, `JWT_ALGORITHM`, `ACCESS_TOKEN_EXPIRE_MINUTES` |
| HTTP | `CORS_ORIGINS`, `TRUSTED_HOSTS`, `MAX_REQUEST_BYTES`, `RATE_LIMIT_*`, `RAG_MAX_FILE_MB`, `UPLOAD_ALLOWED_TYPES`, `CHAT_TIMEOUT_SECONDS`, `CHAT_MAX_CONCURRENCY` |
| Frontend | `BACKEND_API_URL` (set by Compose), `API_*_TIMEOUT_SECONDS` |
| Backups | `BACKUP_DIR`, `BACKUP_KEEP_DAYS` |

The public address of the frontend is `https://<STACK_SERVER_NAME>`; no other setting holds it.

## 4. Checks at start-up

The API always refuses to start without a `SECRET_KEY` of 32 characters. With
`APP_ENV=production` it also refuses:

- a placeholder-looking signing key;
- `DEBUG` or `DB_ECHO` on, or `LOG_LEVEL=DEBUG`;
- rate limiting off, or `CORS_ORIGINS=*`;
- no database settings, a connection as `postgres`, a database password shorter than 16
  characters or placeholder-like, or a database named `*_test` / `*_perf`.

A missing Gemini key only logs a warning: records, tickets and approvals work, chat hands every
case to a person, and documents cannot be uploaded.
