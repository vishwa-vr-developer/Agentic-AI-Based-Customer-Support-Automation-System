# Security guide

The application is **not** claimed to be completely secure. It has been reviewed by its
developer, not by an independent tester. Findings and test details:
[security audit](../reports/security_audit.md).

## 1. Controls

| Area | Control |
|---|---|
| Passwords | Argon2id; no self-registration; set through `manage_users.py` |
| Tokens | Signed JWT with expiry and issuer, fixed algorithm list; no default key |
| Roles and data | Role read from the database on every request; another customer's record is `404` |
| AI | The model never selects tools or identities and cannot approve; output guard; staff approval stored before resume |
| Input | Strict schemas, size limits, parameterised SQL, upload type, signature and expansion checks |
| Abuse | Per-address and per-account sign-in limits; per-user limits on chat, writes and uploads |
| Errors and logs | No internals in responses; redaction; no message text in logs |
| Network | Database on an internal network with no published port; API and frontend on loopback; TLS proxy |
| Containers | Non-root, all capabilities dropped, `no-new-privileges` (database: its image's own user) |
| Database | The application role is not superuser |
| Secrets | Mounted files, never in images or the repository |
| Production start | Unsafe settings stop the API ([list](ENVIRONMENT_SETUP.md#4-checks-at-start-up)) |

## 2. Residual risks

| Risk | Severity | What to do |
|---|---|---|
| The local development PostgreSQL superuser password is weak and was shared in a chat | High | Change it |
| Prompt injection can influence the model's wording (not its permissions) | Medium | Live adversarial testing; keep uploads admin-only |
| No sign-out on the server or token revocation; a stolen token works until expiry (30 min) | Medium | Add revocation if required |
| No multi-factor sign-in | Medium | Add for staff before wide use |
| Rate limits are in memory: reset on restart, one process only; no denial-of-service protection | Medium | Provider or proxy-level protection |
| `FORWARDED_ALLOW_IPS=*`: anything that reaches the backend directly (this host, the containers) can choose its rate-limit address | Low | Narrow it if the backend is exposed further |
| Anyone who knows an email address can use up its sign-in attempts for a minute | Low | |
| No `Content-Security-Policy` header (Streamlit needs inline scripts) | Low | |
| Database traffic inside the host is not encrypted | Low | `sslmode=verify-full` for a remote database |
| Secret files are readable by any local user who can reach them; the directory is owner-only | Low | A managed secret store |
| Conversations and checkpoints are kept indefinitely | Low | Decide a retention policy |
| Backups hold personal data and are not encrypted by the script | Medium | Encrypt copies; restrict access |
| Base images and actions are pinned by tag, not digest; images are not scanned | Low | Add digest pinning and an image scanner |
| Customer text is sent to Google Gemini | Policy | Check your privacy obligations and Google's terms |

## 3. Operating rules

- Change any password or key that has appeared in a chat, ticket or log.
- Give staff individual accounts; there is no shared administrator.
- Apply operating system updates; rebuild images regularly (`build --pull`).
- Run `python scripts/check.py audit` before each release.
- Do not enable `API_DOCS_ENABLED` or `LOG_LEVEL=DEBUG` on a public server.

## 4. If something is wrong

1. Take the proxy down (`docker compose ... stop proxy`) to cut public access.
2. Rotate `secret_key` (signs everyone out), the Gemini key and database passwords
   ([how](ENVIRONMENT_SETUP.md#2-secrets)).
3. Keep logs and a backup before changing data; use the request ids and `audit_logs`.
