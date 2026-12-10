#!/usr/bin/env bash
# Tests the Gitleaks rules of .gitleaks.toml for our own variables (issue #30,
# docs/architecture/secrets.md): values that look real must be found, placeholders, references and
# the dummy values of the tests must not. Uses the same pinned image as scripts/scan.sh and needs
# Docker. The fixtures are written to a temporary directory at run time, from random values, so no
# secret-looking literal sits in this file (the scan of the repository would flag it).
#
#   scripts/test-secret-rules.sh        (or: make test-secret-rules)
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"
export MSYS_NO_PATHCONV=1 # Git Bash on Windows must not rewrite the container paths
GITLEAKS_IMAGE="$(sed -n 's/^GITLEAKS_IMAGE="\(.*\)"$/\1/p' scripts/scan.sh)"
[[ -n "$GITLEAKS_IMAGE" ]] || { echo "GITLEAKS_IMAGE not found in scripts/scan.sh" >&2; exit 1; }

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
mkdir "$work/fixture" "$work/out"
chmod 777 "$work/out"
real_password="$(openssl rand -hex 12)"
real_key="$(openssl rand 32 | openssl base64 -A | tr '+/' '-_')"

# Must be found.
printf 'DATABASE_URL=postgresql+psycopg://doctorholiday_app:%s@db.example.org:5432/doctorholiday\n' \
  "$real_password" > "$work/fixture/found-database-url.env"
printf 'MFA_ENCRYPTION_KEY=%s\n' "$real_key" > "$work/fixture/found-mfa-key.env"

# Must not be found.
cat > "$work/fixture/placeholders.env" <<'FIXTURE'
DATABASE_URL=postgresql+psycopg://doctorholiday_app:CHANGE_ME@localhost:5432/doctorholiday
DATABASE_URL=postgresql+psycopg://doctorholiday_app:${APP_PW}@localhost:5432/doctorholiday
DATABASE_URL: postgresql+psycopg://dh:db-password-sentinel@127.0.0.1:1/doctorholiday
printf 'postgresql+psycopg://doctorholiday_app:%s@postgres:5432/doctorholiday'
MFA_ENCRYPTION_KEY=CHANGE_ME
MFA_ENCRYPTION_KEY=$MFA_KEY
FIXTURE

docker run --rm -e HOME=/tmp --tmpfs /tmp:exec \
  -v "$(pwd -W 2> /dev/null || pwd):/repo:ro" -v "$(cd "$work" && pwd -W 2> /dev/null || echo "$work"):/work" \
  "$GITLEAKS_IMAGE" dir /work/fixture --config /repo/.gitleaks.toml --no-banner --redact \
  --report-format json --report-path /work/out/report.json --exit-code 0 > /dev/null

failures=0
check() { # description expected-count rule-id file
  local found
  found="$(python3 -c 'import json, sys
rule, name = sys.argv[1:3]
print(sum(1 for f in json.load(sys.stdin) if f["RuleID"] == rule and f["File"].endswith(name)))'     "$3" "$4" < "$work/out/report.json")"
  if [[ "$found" == "$2" ]]; then
    echo "PASS  $1"
  else
    echo "FAIL  $1 (expected $2 finding(s), got $found)"
    failures=$((failures + 1))
  fi
}
check "a DATABASE_URL with a password is found" 1 doctorholiday-database-url found-database-url.env
check "a MFA_ENCRYPTION_KEY with a key is found" 1 doctorholiday-mfa-encryption-key found-mfa-key.env
check "placeholders, references and test dummies are not found (database URL)" 0 doctorholiday-database-url placeholders.env
check "placeholders and references are not found (MFA key)" 0 doctorholiday-mfa-encryption-key placeholders.env

[[ "$failures" == 0 ]] || { echo "$failures check(s) failed" >&2; exit 1; }
echo "all secret rule checks passed"
