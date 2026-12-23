#!/bin/sh
# Runs once, when the postgres volume is first initialised.
#
# The image's POSTGRES_USER is a superuser, and PostgreSQL skips row-level
# security for superusers. So the app gets its own ordinary role that owns
# its database: migrations work, and the tenant policies apply to it.
set -eu

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<SQL
CREATE ROLE "$APP_DB_USER" LOGIN PASSWORD '$APP_DB_PASSWORD' NOSUPERUSER NOBYPASSRLS NOCREATEROLE;
CREATE DATABASE "$APP_DB_NAME" OWNER "$APP_DB_USER";
SQL
