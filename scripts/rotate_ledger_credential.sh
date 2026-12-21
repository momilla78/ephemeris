#!/usr/bin/env bash
# Rotates the Cost Ledger dashboard key, the one the URL must carry as ?key=.
# Also writes the first key after the first `terraform apply` (the store starts empty).
#
# The key lives only in the CloudFront KeyValueStore cost-ledger-auth (entry
# "dashboard_key", read by the auth function) and in EPHEMERIS_LEDGER_SOURCE in .env.
# Terraform never sees it. This script:
#   1. makes a new random key (openssl), never printed and never on a command line;
#   2. writes it into the store, with the store's ETag so a concurrent change fails;
#   3. puts it in .env, replacing key= in EPHEMERIS_LEDGER_SOURCE;
#   4. checks the new key answers 200 and the old one 403 (the store updates in seconds).
# Then update any bookmark of the dashboard: the new URL is in .env.
#
# Needs credentials for the automation account, and that account's id in
# EPHEMERIS_AUTOMATION_ACCOUNT_ID: the script refuses to run with credentials for any
# other account. For example, with an SSO profile:
#   aws sso login --profile automation
#   eval "$(aws configure export-credentials --profile automation --format env)"
#   EPHEMERIS_AUTOMATION_ACCOUNT_ID=111122223333 scripts/rotate_ledger_credential.sh
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
env_file="$root/.env"
store="cost-ledger-auth"
fail() { echo "rotate: $*" >&2; exit 1; }

automation_account="${EPHEMERIS_AUTOMATION_ACCOUNT_ID:-}"
[[ "$automation_account" =~ ^[0-9]{12}$ ]] ||
  fail "set EPHEMERIS_AUTOMATION_ACCOUNT_ID to the 12-digit id of the automation account"
for tool in aws curl openssl python3; do
  command -v "$tool" >/dev/null || fail "$tool not found"
done
[[ -f "$env_file" ]] || fail "$env_file not found"
grep -q '^EPHEMERIS_LEDGER_SOURCE=https://[^?]*?key=' "$env_file" ||
  fail "EPHEMERIS_LEDGER_SOURCE in .env must be https://<host>/data.json?key=<key>"

account="$(aws sts get-caller-identity --query Account --output text 2>/dev/null)" ||
  fail "no AWS credentials: log in to the automation account first (see the header)"
[[ "$account" == "$automation_account" ]] || fail "these credentials are not for the automation account"

arn="$(aws cloudfront describe-key-value-store --name "$store" --query KeyValueStore.ARN --output text)"
etag="$(aws cloudfront-keyvaluestore describe-key-value-store --kvs-arn "$arn" --query ETag --output text)"
old_url="$(grep '^EPHEMERIS_LEDGER_SOURCE=' "$env_file" | head -1 | cut -d= -f2-)"

new="$(openssl rand -hex 24)"
[[ "$new" =~ ^[0-9a-f]{48}$ ]] || fail "openssl did not return a key"
# The key never appears in a process list: printf is a shell builtin, and the aws CLI
# reads it from a private file (it cannot read --cli-input-json from a pipe), removed on exit.
request="$(mktemp)"
trap 'rm -f "$request"' EXIT
chmod 600 "$request"
printf '{"KvsARN":"%s","Key":"dashboard_key","Value":"%s","IfMatch":"%s"}' "$arn" "$new" "$etag" >"$request"
aws cloudfront-keyvaluestore put-key --cli-input-json "file://$request" >/dev/null ||
  fail "the store refused the new key: nothing changed, the old key still works"
rm -f "$request"
echo "rotate: new key stored in $store"

# .env keeps its permissions; only the key= value of that one line changes.
NEW_KEY="$new" python3 - "$env_file" <<'EOF'
import os, re, sys
path = sys.argv[1]
with open(path) as fh:
    lines = fh.readlines()
for i, line in enumerate(lines):
    if line.startswith("EPHEMERIS_LEDGER_SOURCE="):
        lines[i] = re.sub(r"([?&]key=)[^&\s]*", lambda m: m.group(1) + os.environ["NEW_KEY"], line, count=1)
        break
with open(path, "w") as fh:
    fh.writelines(lines)
EOF
new_url="$(grep '^EPHEMERIS_LEDGER_SOURCE=' "$env_file" | head -1 | cut -d= -f2-)"
[[ "$new_url" != "$old_url" ]] || fail ".env was not updated: the new key is in the store but not in .env"
echo "rotate: .env updated"

# The URL goes to curl through its config on stdin, never on the command line.
status() { printf 'url = "%s"\n' "$1" | curl -s -o /dev/null -w '%{http_code}' --max-time 20 -K -; }
for _ in $(seq 1 24); do
  [[ "$(status "$new_url")" == "200" ]] && break
  sleep 5
done
[[ "$(status "$new_url")" == "200" ]] || fail "the new key does not open the dashboard after 2 minutes"
[[ "$(status "$old_url")" == "403" ]] || fail "the old key still opens the dashboard"
echo "rotate: new key 200, old key 403. Update any bookmark of the dashboard (the URL is in .env)."
