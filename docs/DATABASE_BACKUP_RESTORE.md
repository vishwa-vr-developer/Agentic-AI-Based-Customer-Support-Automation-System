# Database backup and restore

## 1. What is backed up

One `pg_dump` custom-format file holds the whole application database: accounts and business
records, conversation history, audit and agent logs, document text **and embeddings**, and the
LangGraph checkpoints. Embeddings are restored as they were; nothing is re-embedded.

Not in the dump: the original uploaded files (`uploads` volume, archived separately), database
roles and passwords, `secrets/`, `.env.production` and certificates. Keep copies of the secrets
and settings somewhere safe.

## 2. Back up, verify, restore

```bash
python3 scripts/db_backup.py --compose backup                    # into backups/
python3 scripts/db_backup.py --compose verify backups/<file>.dump
python3 scripts/db_backup.py --compose restore backups/<file>.dump --database support_restored
```

| Command | What it does |
|---|---|
| `backup` | Dump and a `.json` manifest (checksum, schema revision, row counts taken from the same snapshot); uploads archive; deletes backups older than `BACKUP_KEEP_DAYS` (14), never the newest |
| `verify` | Checks the checksum, restores into a temporary database, compares every table's row count, drops the temporary database |
| `restore` | Same checks; writes only to a database that does not exist or has no tables |

Without Docker, drop `--compose` and set `PGHOST`, `PGPORT`, `PGUSER`, `PGPASSWORD` (a superuser
for `verify` and `restore`), `PG_BIN` if the tools are not on `PATH`, and pass `--database`.

The equivalent manual commands:

```bash
docker compose --env-file .env.production exec -T db pg_dump -U postgres -Fc support > support.dump
docker compose --env-file .env.production exec -T db pg_restore -U postgres --single-transaction \
  -d <new empty database> < support.dump
```

## 3. Schedule (set up by you; not automated)

Example crontab on the server:

```cron
15 2 * * *  cd /opt/support && python3 scripts/db_backup.py --compose backup >> backups/backup.log 2>&1
30 3 * * 0  cd /opt/support && python3 scripts/db_backup.py --compose verify "$(ls -t backups/*.dump | head -1)" >> backups/backup.log 2>&1
```

Also:

- Copy backups to a **different machine or storage service**, encrypted first (for example with
  `age` or `gpg`). A backup on the same disk does not survive losing the disk.
- Alert when no new `.dump` appears for a day or a verify fails.
- Backups contain personal data: files are created owner-only; apply the same access rules and
  retention to every copy.

## 4. Recovery

### Bad data or a bad release (server still running)

1. `docker compose ... stop frontend backend`
2. Back up the current state first.
3. Restore the chosen dump into a **new** database, for example `support_restored`.
4. Check it (`psql`, row counts, a few records).
5. Set `STACK_DB_NAME=support_restored` in `.env.production`, run the older release if the
   schema requires it, then `up -d --wait`.

The previous database stays untouched until you remove it yourself. Everything written after
the backup was taken is not in the restored copy.

### Lost server

1. Install Docker, get the code, restore `secrets/` and `.env.production`.
2. `docker compose --env-file .env.production up -d --wait db` (creates the role and an empty database).
3. `python3 scripts/db_backup.py --compose restore <file>.dump --database support`
4. `docker compose --env-file .env.production run --rm migrate`, then `up -d --wait`.
5. Restore uploaded files:
   `docker compose --env-file .env.production exec -T backend tar -C /app/knowledge_base -xf - < <file>.uploads.tar`
6. `python3 scripts/smoke_test.py`

### LangGraph checkpoints

They are in the same dump, so paused approvals can still be decided after a restore. A case
approved after the backup was taken is pending again: check refunds with the payment records
before deciding twice.

## 5. What has been tested

On an isolated PostgreSQL 18 + pgvector server, without Docker: `backup`, `verify`, restore into
a new database and onto a freshly initialised one, refusal to overwrite, detection of a damaged
file, identical checksums of embeddings, checkpoints, messages and audit rows, and the API
serving the restored data. **Not tested:** the `--compose` mode, the uploads archive and the
cron schedule. The CI workflow exercises the `--compose` mode.
