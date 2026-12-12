#!/usr/bin/env bash
# Passive security scan of the live sites (level 3), started by hand.
#
# Targets: the `monitor.urls` of every non-archived project in registry/ - the same
# list the uptime collector checks. There is no default target. List only sites you
# own or are authorized to test: even a passive scan is traffic you are responsible for.
# OWASP ZAP baseline: it crawls the site for at most two minutes and only reads the
# responses (headers, cookies, content). No attack is sent, and form submission is
# turned off, so no form is ever sent.
#
# Results go to data/security/site-scans/YYYY-MM-DD/<host>.json; the next
# Ephemeris run turns high and medium alerts into signals.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
REPO="$(pwd)"
IMAGE="ghcr.io/zaproxy/zaproxy:stable"
OUT="$REPO/data/security/site-scans/$(date +%Y-%m-%d)"

PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
if ! docker info >/dev/null 2>&1; then
  echo "Docker is not running: start Docker Desktop and run this again." >&2
  exit 1
fi

targets=$(.venv/bin/python - <<'EOF'
from core.registry import load_registry
for p in load_registry():
    if p.get("status") != "archived":
        for url in (p.get("monitor") or {}).get("urls", []):
            print(url)
EOF
)
if [ -z "$targets" ]; then
  echo "No monitor.urls in registry/: nothing to scan." >&2
  exit 1
fi

mkdir -p "$OUT"
status=0
for url in $targets; do
  case "$url" in https://*) ;; *) echo "Skipping $url: only https URLs." >&2; continue ;; esac
  host=$(printf '%s' "$url" | sed -E 's#^https://([^/:]+).*#\1#')
  echo "Scanning $url ..."
  # Exit codes: 0 clean, 1 failures, 2 warnings, 3 error. Only 3 is a problem here:
  # what was found is in the report.
  set +e
  docker run --rm -v "$OUT:/zap/wrk:rw" "$IMAGE" zap-baseline.py \
    -t "$url" -m 2 -J "$host.json" -I \
    -z "-config spider.processform=false -config spider.postform=false" >/dev/null
  rc=$?
  set -e
  if [ "$rc" -ge 3 ]; then
    echo "  ZAP failed on $url (exit $rc)" >&2
    status=1
  else
    echo "  done: $OUT/$host.json"
  fi
done

echo
echo "Results in $OUT. They become signals on the next Ephemeris run (the scheduled"
echo "one, or now: set -a && . ./.env && set +a && .venv/bin/python run.py)."
exit $status
