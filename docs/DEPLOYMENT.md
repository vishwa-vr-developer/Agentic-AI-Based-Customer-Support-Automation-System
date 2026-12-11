# Deployment

**Deployed once as a demonstration (2026-12-11):** option B on one AWS EC2 server (t3.small,
2 GB RAM plus 2 GB swap, Ubuntu 26.04) with fictional data, using an `sslip.io` host name and a
Let's Encrypt certificate. Backups, monitoring and certificate renewal have not been exercised
there. [Final verification](../reports/final_verification.md) records the earlier testing.

## 1. Before real customers

- [ ] CI passes on your copy of the code (first real build of the images)
- [ ] A Gemini key is set and `python scripts/check.py live` passes
- [ ] Retrieval threshold and refund business rules reviewed (defaults are not policy)
- [ ] Someone watches the escalation and approval queues: nobody is notified
- [ ] Escalation wording risk accepted or fixed ([agent evaluation](../reports/agent_evaluation.md))
- [ ] Backups scheduled, copied off the server and verified once
- [ ] [Security guide](SECURITY_GUIDE.md) residual risks accepted

## 2. Architecture

See [PROJECT_ARCHITECTURE.md](PROJECT_ARCHITECTURE.md). One host, Docker Compose, Nginx for TLS;
only ports 80 and 443 public.

## 3. Option A: local Docker

Follow [DOCKER_GUIDE.md](DOCKER_GUIDE.md). Nothing listens beyond `127.0.0.1`.

## 4. Option B: one Linux server (VPS)

Assumes Ubuntu LTS or Debian, 2 CPUs and 4 GB RAM as a starting point (not load tested).

1. **Server.** Update packages, create a non-root deploy user, use SSH keys and disable password
   login.
2. **Docker.** Install Docker Engine and the Compose plugin from
   [Docker's instructions](https://docs.docker.com/engine/install/). The `docker` group is
   equivalent to root: add only the deploy user.
3. **Firewall.** Allow 22, 80 and 443 only (also in the provider's firewall). Docker's published
   ports bypass `ufw`; this stack publishes everything except the proxy on `127.0.0.1`.
4. **DNS.** Point an A/AAAA record, for example `support.example.com`, at the server.
5. **Code and settings.** Clone into `/opt/support`; run `python3 scripts/init_secrets.py`; copy
   `.env.production.example` to `.env.production`; set `STACK_SERVER_NAME` and the Gemini key.
6. **Start** as in the [Docker guide](DOCKER_GUIDE.md): build, `db`, `migrate`, `up`.
7. **HTTPS** (section 5).
8. **Persistence.** Data is in the `pgdata` and `uploads` volumes. Containers restart after a
   reboot (`restart: unless-stopped`).
9. **Backups.** [Schedule them](DATABASE_BACKUP_RESTORE.md#3-schedule-set-up-by-you-not-automated).
10. **Updates.** Fetch the release, `build`, back up, `run --rm migrate`, `up -d --wait`,
    `python3 scripts/smoke_test.py`. The [deploy workflow](CI_CD_GUIDE.md) does this over SSH.

## 5. HTTPS

The `proxy` service redirects HTTP to HTTPS, accepts only `STACK_SERVER_NAME`, and forwards
`/api/` to FastAPI and everything else to Streamlit. It needs `certs/fullchain.pem` and
`certs/privkey.pem`. Certificates and keys are git-ignored; never commit them.

**With Let's Encrypt** (after DNS points here). The proxy will not start without a certificate,
so start with a temporary one:

```bash
mkdir -p certs/acme
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=support.example.com \
  -keyout certs/privkey.pem -out certs/fullchain.pem
sudo chown 101:101 certs/privkey.pem          # the user nginx runs as
docker compose --env-file .env.production --profile https up -d --wait

sudo apt install certbot
sudo certbot certonly --webroot -w "$PWD/certs/acme" -d support.example.com \
  --deploy-hook "sh $PWD/docker/nginx/renew-hook.sh"
```

**Renewal.** The certbot package installs a timer; the saved hook copies the new certificate and
reloads Nginx. Test with `sudo certbot renew --dry-run`, and monitor the expiry date. Issuing
the first certificate this way worked on 2026-12-11; renewal has **not been tested**.

**With your own certificate:** put the full chain and key in `certs/`, set the ownership above.

Always include `--profile https` in later `up` and `down` commands.

## 6. Option C: cloud services

Provider-neutral outline. **None of this is implemented or tested**; it is future work.

| Part | Managed equivalent | What you must do |
|---|---|---|
| `db` | Managed PostgreSQL 15+ with pgvector | Create a non-superuser role and database; have an administrator run `CREATE EXTENSION vector`; set `DATABASE_URL` with `?sslmode=verify-full` |
| `migrate` | One-off job using the backend image | `python /app/scripts/migrate.py` before each release |
| `backend` | Container service, **exactly one instance** | Secrets as files or variables; health check `/health/ready`; no public address needed if the frontend reaches it privately |
| `frontend` | Container service, one instance (or sticky sessions) | `BACKEND_API_URL`; WebSocket support |
| `proxy` | Load balancer with managed certificate | Overwrite `X-Forwarded-For`; allow long requests (190 s) |
| `uploads` | Persistent disk | |
| Logs, backups | Platform logging, automated snapshots | Still test restores |

Set `FORWARDED_ALLOW_IPS` to the addresses of your proxy and frontend, not `*`, if anything else
can reach the backend, and `TRUSTED_HOSTS` to the names it is called by.

## 7. Database setup and migrations

- **First start:** `docker/postgres/init/` creates a non-superuser role and database and enables
  `vector`.
- **Every release:** `run --rm migrate`. It is never run automatically by `up`.
  `run --rm migrate python /app/scripts/migrate.py --check` reports without changing (exit 2 if
  an upgrade is needed).
- Migrations run in one transaction: a failure leaves the previous schema.
- **Back up first.** Large tables may be locked while indexes are built; plan a quiet window.
- **Rollback:** do not run `alembic downgrade` on production: the downgrades drop tables and
  columns with their data. Redeploy the previous release if the schema is compatible, otherwise
  restore the backup into a new database.

## 8. Monitoring and logging

| Check | How | Alert when |
|---|---|---|
| Public uptime | `GET https://<name>/health/live` | Not 200 |
| Readiness (database, pgvector, schema) | `GET http://127.0.0.1:8000/health/ready` on the server | Not 200 |
| Containers | `docker compose ps` | Not `healthy`, or restart count rising |
| Errors and latency | `docker compose logs --no-log-prefix --since 1h backend \| python3 scripts/log_report.py` | Any 5xx; p95 rising |
| Certificate | Expiry date | Under 14 days |
| Disk | `df -h`, `docker system df` | Over 80% |
| Backups | Newest file age, verify result | Older than 26 h, or failed |
| Work queues | Staff dashboard | Pending approvals or escalations waiting |
| Gemini | Provider console | Quota, errors, cost |

The API writes one JSON object per line: time, level, logger, request id, and for requests the
method, route template, status and duration. The same request id is returned in `X-Request-ID`
and stored with agent traces and audit rows, which hold agent names and tool metadata. Passwords,
tokens, message text and model reasoning are not logged. Docker rotates the files; to keep more,
ship them to a log service.

No Prometheus or Grafana is included: for one process the checks above are enough to start.

## 9. Troubleshooting

| Symptom | Look at |
|---|---|
| 502 from the proxy | `docker compose ps`; is the backend or frontend healthy? |
| Page loads but stays blank behind another proxy | It must forward WebSockets on `/_stcore/stream` |
| Chat always escalates | Gemini key or model names; `ai_service` in `/health` |
| Upload refused as too large | `RAG_MAX_FILE_MB`, Nginx `client_max_body_size`, Streamlit `maxUploadSize` |
| `429` on sign-in | Rate limit (10 per minute per address and per account) |
| `400 Invalid host header` | `STACK_SERVER_NAME` / `TRUSTED_HOSTS` |
| Everything signed out | Backend or frontend restarted, or the signing key changed |

Container problems: [DOCKER_GUIDE.md](DOCKER_GUIDE.md#5-problems).
