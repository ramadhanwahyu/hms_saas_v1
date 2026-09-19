#!/bin/sh
set -eu

case "${HMS_APP_DB_NAME:-}" in
  ''|*[!a-z0-9_]*) echo 'HMS_APP_DB_NAME must use lowercase letters, digits, or underscores.' >&2; exit 1 ;;
esac
case "${HMS_APP_DB_USER:-}" in
  ''|*[!a-z0-9_]*) echo 'HMS_APP_DB_USER must use lowercase letters, digits, or underscores.' >&2; exit 1 ;;
esac
if [ -z "${HMS_APP_DB_PASSWORD:-}" ]; then
  echo 'HMS_APP_DB_PASSWORD must be set.' >&2
  exit 1
fi
if [ "$HMS_APP_DB_USER" = "$POSTGRES_USER" ]; then
  echo 'The application role must differ from the PostgreSQL administrator.' >&2
  exit 1
fi
if [ "$HMS_APP_DB_NAME" = "$POSTGRES_DB" ]; then
  echo 'The application database must differ from the PostgreSQL maintenance database.' >&2
  exit 1
fi

# Read secrets from the container environment inside psql. This keeps the role
# password out of command arguments and quotes identifiers/literals safely.
psql --set=ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\getenv app_database HMS_APP_DB_NAME
\getenv app_user HMS_APP_DB_USER
\getenv app_password HMS_APP_DB_PASSWORD
SELECT format(
    'CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION',
    :'app_user', :'app_password'
) \gexec
SELECT format('CREATE DATABASE %I OWNER %I', :'app_database', :'app_user') \gexec
SQL
