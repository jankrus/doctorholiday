#!/usr/bin/env bash
# Creates the git-ignored .env for `make dev` (#29) if it does not exist: the DATABASE_URL with the
# generated password of the application role and a fresh MFA_ENCRYPTION_KEY. Never overwrites an
# existing .env (the key encrypts stored TOTP secrets) and never prints a value.
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"
if [[ -e .env ]]; then
  echo ".env exists, left unchanged"
  exit 0
fi

umask 077
app_password="$(tr -d '\r\n' < .secrets/db_app_password)"
mfa_key="$(openssl rand 32 | openssl base64 -A | tr '+/' '-_')"
{
  printf 'DATABASE_URL=postgresql+psycopg://doctorholiday_app:%s@db:5432/doctorholiday\n' "$app_password"
  printf 'MFA_ENCRYPTION_KEY=%s\n' "$mfa_key"
} > .env
echo "Created .env (git-ignored)"
