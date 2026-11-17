#!/usr/bin/env bash
# Coordinator-approved fresh DEV container only; no business table DDL.
set -euo pipefail
[ "${POSTGRES_USER:-}" = "ferx_business_bootstrap" ] || exit 78
[ "${POSTGRES_DB:-}" = "postgres" ] || exit 78
export FERX_BUSINESS_OWNER_PASSWORD="$(cat /run/secrets/owner_password)"
export FERX_BUSINESS_RUNTIME_PASSWORD="$(cat /run/secrets/runtime_password)"
[ -n "$FERX_BUSINESS_OWNER_PASSWORD" ] && [ -n "$FERX_BUSINESS_RUNTIME_PASSWORD" ] || exit 78
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<'SQL'
\getenv owner_password FERX_BUSINESS_OWNER_PASSWORD
\getenv runtime_password FERX_BUSINESS_RUNTIME_PASSWORD
CREATE ROLE ferx_business_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS PASSWORD :'owner_password';
CREATE ROLE ferx_business_runtime LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS PASSWORD :'runtime_password';
CREATE DATABASE ferx_business_dev OWNER ferx_business_owner;
REVOKE CONNECT, TEMPORARY ON DATABASE postgres FROM PUBLIC;
REVOKE CONNECT, TEMPORARY ON DATABASE template1 FROM PUBLIC;
REVOKE ALL ON DATABASE ferx_business_dev FROM PUBLIC;
GRANT CONNECT ON DATABASE ferx_business_dev TO ferx_business_runtime;
\connect ferx_business_dev
REVOKE ALL ON SCHEMA public FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE ferx_business_owner REVOKE ALL ON TABLES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE ferx_business_owner REVOKE ALL ON SEQUENCES FROM PUBLIC;
SQL
unset FERX_BUSINESS_OWNER_PASSWORD FERX_BUSINESS_RUNTIME_PASSWORD
