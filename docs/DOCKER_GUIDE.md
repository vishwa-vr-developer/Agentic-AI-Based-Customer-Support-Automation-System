# Docker guide

Needs a recent Docker Engine or Docker Desktop with Compose v2.

> These files have not been built or run with Docker on the development machine (it has no
> Docker). The CI workflow builds and runs them; check that it passes before relying on them.
> See [final verification](../reports/final_verification.md).

## 1. First start

From the repository root. PowerShell users: `Copy-Item` instead of `cp`, `python` instead of `python3`.

```bash
python3 scripts/init_secrets.py                    # creates secrets/ with random values
cp .env.production.example .env.production         # then review it
# paste your Gemini API key into secrets/gemini_api_key (no quotes)

docker compose --env-file .env.production build
docker compose --env-file .env.production up -d --wait db
docker compose --env-file .env.production run --rm migrate
docker compose --env-file .env.production up -d --wait
```

Frontend: http://127.0.0.1:8501. API: http://127.0.0.1:8000.

Create the first administrator (asks for the password twice):

```bash
docker compose --env-file .env.production exec backend \
  python /app/scripts/manage_users.py create you@your-domain --name "Your Name" --role ADMIN
```

To try it with the fictional data instead (test installations only):

```bash
docker compose --env-file .env.production exec -e APP_ENV=development backend \
  python /app/scripts/seed_database.py
docker compose --env-file .env.production exec backend \
  python /app/scripts/manage_users.py set-password admin@example.com
```

Sample knowledge documents (needs the Gemini key and an administrator):

```bash
docker compose --env-file .env.production exec backend python /app/scripts/ingest_documents.py --samples
```

## 2. Daily commands

Add `--env-file .env.production` to each (omitted here for length).

| Task | Command |
|---|---|
| Status and health | `docker compose ps` |
| Follow logs | `docker compose logs -f backend frontend` |
| Stop (keeps data) | `docker compose stop` |
| Start again | `docker compose up -d --wait` |
| Restart one service | `docker compose restart backend` |
| Remove containers (keeps volumes) | `docker compose down` |
| Apply a changed `.env.production` | `docker compose up -d --wait` |
| After changing code | `build`, back up, `run --rm migrate`, `up -d --wait` |

**`docker compose down -v` and `docker volume rm` delete the database.** Do not use them on an
installation with data.

## 3. Images

| Image | Built from | Contents |
|---|---|---|
| `agentic-support-backend` | `Dockerfile`, target `backend` | API, migrations, admin scripts, sample documents |
| `agentic-support-frontend` | `Dockerfile`, target `frontend` | Streamlit app only |

Python 3.13 slim, two-stage (dependencies built separately), runtime packages only, versions
pinned by `backend/constraints.txt`, user `10001`. `.dockerignore` sends only listed files to
the build, so `.env` files, secrets, certificates and backups cannot get into an image.

## 4. Services

| Service | Restart | Health check | Notes |
|---|---|---|---|
| `db` | unless-stopped | `pg_isready` over TCP | `pgvector/pgvector:0.8.7-pg18-trixie`, volume `pgdata` |
| `migrate` | never | none | Profile `tools`; only upgrades |
| `backend` | unless-stopped | `/health/ready` | Waits for a healthy database; 45 s to finish requests on stop |
| `frontend` | unless-stopped | `/_stcore/health` | Waits for a healthy backend |
| `proxy` | unless-stopped | local port 8081 | Profile `https`; see [DEPLOYMENT.md](DEPLOYMENT.md) |

Application containers drop all Linux capabilities. Docker keeps five 10 MB log files per service.
Docker restarts containers that **exit**, not ones that become unhealthy: monitor health.

## 5. Problems

| Symptom | Cause and action |
|---|---|
| `env file ... .env.production not found` | Copy the example (step 1) |
| `invalid mount config ... secrets/...` | Run `python3 scripts/init_secrets.py` |
| `backend` unhealthy after first start | Migrations not run: `run --rm migrate` |
| `Unsafe production configuration: ...` in logs | The message names each setting to fix |
| `password authentication failed` | The password file changed after the database was created. The database keeps the old one: change it with `ALTER ROLE`, or restore the old file |
| `db` fails on its very first start | Fix the cause. First-time setup does not run again on a non-empty volume; **only on a brand-new installation with no data**, remove the volume and retry |
| Port already in use | Change `STACK_BACKEND_PORT` / `STACK_FRONTEND_PORT` |
| `: not found` or `^M` from the init script | Windows line endings: the `.sh` file must use LF |

## 6. PostgreSQL major versions

The `pgdata` volume is tied to PostgreSQL 18. Do not change the image to another major version
on the same volume: back up, start a new stack and restore.
