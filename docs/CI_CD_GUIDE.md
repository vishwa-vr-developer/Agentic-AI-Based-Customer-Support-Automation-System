# CI/CD guide

**Neither workflow has ever run**: the project is not yet a git repository on GitHub. Their
syntax was checked against GitHub's published schema only.

## 1. Start using it

```bash
git init
git add .
git status          # confirm no .env, secrets/, certs/ or backups/ are listed
git commit -m "Initial commit"
```

Create a private repository and push to `main`. Expect to fix something on the first run.

## 2. `ci.yml`

Runs on pushes to `main`/`master`, pull requests and on demand. Needs **no secrets** and cannot
call Gemini.

| Job | Steps | Fails the run |
|---|---|---|
| Lint and file checks | `ruff check`, `ruff format --check`, actionlint, hadolint | All except the format check |
| Tests | Python 3.13 (pinned) and 3.11; PostgreSQL with pgvector; non-superuser role; unit, integration, API, agent, RAG, security, performance, evaluation, frontend | Yes; a missing database fails instead of skipping |
| Security checks | Bandit (medium and above), pip-audit | Yes |
| Images and stack | Build both images; non-root and no settings files; compose config; migrate; start; database not published; seed; smoke test; HTTPS proxy; backup, verify, restore; restart keeps data; no secrets in logs | Yes |

Pip downloads and image layers are cached.

**Formatting.** The existing code was written without the formatter, so that step reports and
does not fail. To enforce it: run `ruff format .`, run the tests, commit that change alone, then
delete `continue-on-error`.

Recommended repository settings: require these checks before merging; enable secret scanning and
Dependabot.

## 3. `deploy.yml` (template)

Manual only: choose a tag or commit. It connects over SSH to one server prepared as in
[DEPLOYMENT.md](DEPLOYMENT.md#4-option-b-one-linux-server-vps), checks out that ref, builds,
backs up, migrates, starts and runs the smoke test. It does not check that CI passed for the
ref: check that yourself.

In **Settings → Environments → `production`**, add required reviewers (this is the approval
step; availability on private repositories depends on your GitHub plan) and:

| Name | Kind | Value |
|---|---|---|
| `DEPLOY_HOST` | secret | Server name or address |
| `DEPLOY_USER` | secret | Deploy user (in the `docker` group) |
| `DEPLOY_SSH_KEY` | secret | Private key used only for deployment |
| `DEPLOY_KNOWN_HOSTS` | secret | Output of `ssh-keyscan <host>`, checked against the server |
| `DEPLOY_PATH` | variable | For example `/opt/support` |

The server holds `.env.production` and `secrets/`; the workflow never sees them. The server also
needs read access to the repository (a read-only deploy key).

A failed deploy does not roll back by itself. See
[rollback](DEPLOYMENT.md#7-database-setup-and-migrations).

## 4. Updating dependencies

Upgrade in `.venv`, run `python scripts/check.py all`, then
`pip freeze > backend/constraints.txt` and re-add the Linux-only `uvloop` line. CI action and
image versions are pinned to major or minor tags; update them on a schedule.
