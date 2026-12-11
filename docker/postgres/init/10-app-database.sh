#!/bin/sh
# Runs once, when the PostgreSQL data volume is empty. Creates the application's role
# (not a superuser), its database, and the pgvector extension (which needs a superuser).
(
    set -eu
    : "${DB_NAME:?DB_NAME is not set}" "${DB_USER:?DB_USER is not set}"

    password_file="${APP_DB_PASSWORD_FILE:-/run/secrets/app_db_password}"
    APP_DB_PASSWORD=$(cat "$password_file")
    if [ "${#APP_DB_PASSWORD}" -lt 16 ]; then
        echo "The application database password must be at least 16 characters." >&2
        exit 1
    fi
    export APP_DB_PASSWORD  # read by psql itself, so it never appears in a command line

    psql -X -v ON_ERROR_STOP=1 --username "${POSTGRES_USER:-postgres}" --dbname postgres \
        -v db_name="$DB_NAME" -v db_user="$DB_USER" <<'SQL'
SET log_min_error_statement = panic;  -- a failed statement must not log the password
\getenv app_password APP_DB_PASSWORD
SELECT format('CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD %L',
              :'db_user', :'app_password')
 WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'db_user') \gexec
SELECT format('CREATE DATABASE %I OWNER %I', :'db_name', :'db_user')
 WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'db_name') \gexec
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', :'db_name') \gexec
SQL

    psql -X -v ON_ERROR_STOP=1 --username "${POSTGRES_USER:-postgres}" --dbname "$DB_NAME" \
        -c 'CREATE EXTENSION IF NOT EXISTS vector'
    echo "Application role and database are ready."
)
