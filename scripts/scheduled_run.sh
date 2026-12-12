#!/bin/bash
# Daily unattended run, driven by launchd.
#
# Everything in here exists for one reason: an unattended job that fails
# quietly is worse than no job at all. It would leave a dashboard showing
# confident, stale numbers - the exact failure this tool was built to catch.
#
# So every exit path writes a heartbeat, and the local_env collector reads it
# back on the next successful run. A failure also raises a macOS notification
# and a Slack message, because the next successful run might be days away.
#
# Deliberately holds no credentials. It reads the ledger data over HTTPS with
# the key already in .env, uses the gh session from the keychain, and pushes
# over HTTPS with that same session (git's credential helper for github.com is
# `gh auth git-credential`, set by `gh auth setup-git`). Nothing AWS.

set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# State and logs live outside the repo, in the places macOS keeps them: a log
# appended every day does not belong in a repository, and nothing here has to be
# gitignored, which keeps the sensitive-file patterns untouched.
STATE_DIR="$HOME/Library/Application Support/Ephemeris"
HEARTBEAT="$STATE_DIR/last_run.json"
LOG="$HOME/Library/Logs/Ephemeris/scheduled_run.log"
LOG_KEEP=500

mkdir -p "$STATE_DIR" "$(dirname "$LOG")" 2>/dev/null

log() { printf '%s  %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >> "$LOG"; }

notify() {
    # Best effort. If osascript is unavailable the heartbeat still records it.
    /usr/bin/osascript -e "display notification \"$1\" with title \"Ephemeris\"" \
        >/dev/null 2>&1 || true
}

STARTED="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

heartbeat() {
    # $1 = ok|failed, $2 = step, $3 = message
    /bin/cat > "$HEARTBEAT" <<JSON
{
  "started_at": "$STARTED",
  "finished_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
  "status": "$1",
  "step": "$2",
  "message": $(printf '%s' "$3" | /usr/bin/python3 -c 'import json,sys; print(json.dumps(sys.stdin.read()))')
}
JSON
}

notify_slack_failure() {
    # In a subshell, because this can run before the job loaded .env, and with
    # the system python, because a broken venv is one of the failures it reports.
    (
        set -a
        # shellcheck disable=SC1091
        . "$REPO/.env" 2>/dev/null
        set +a
        /usr/bin/python3 "$REPO/scripts/notify.py" --failure "$1"
    ) >> "$LOG" 2>&1 || true
}

die() {
    log "FAILED [$1] $2"
    heartbeat failed "$1" "$2"
    notify "Run failed: $2"
    notify_slack_failure "$2"
    trim_log
    exit 1
}

trim_log() {
    if [ -f "$LOG" ]; then
        /usr/bin/tail -n "$LOG_KEEP" "$LOG" > "$LOG.tmp" 2>/dev/null &&
            /bin/mv "$LOG.tmp" "$LOG"
    fi
}

retry() {
    # GitHub answers 500 now and then, and a snapshot that merely got pushed late
    # must not page anyone as a failed run. Takes about 90 seconds to give up.
    local attempt
    for attempt in 1 2 3 4; do
        "$@" >> "$LOG" 2>&1 && return 0
        log "attempt $attempt failed: $*"
        [ "$attempt" -lt 4 ] && /bin/sleep $((attempt * 15))
    done
    return 1
}

log "--- start ---"

# --- preconditions -----------------------------------------------------------
# If the repo sits on a synced or external volume that is not mounted, the path
# may resolve with the contents absent: check for a file we know exists rather
# than for the directory.
[ -f "$REPO/run.py" ] || die preconditions \
    "run.py not found in $REPO: volume probably not mounted"

PY="$REPO/.venv/bin/python"
[ -x "$PY" ] || die preconditions \
    "venv missing: recreate it with python3.11 -m venv .venv && .venv/bin/pip install -r requirements.txt"

[ -f "$REPO/.env" ] || die preconditions ".env missing: EPHEMERIS_LEDGER_SOURCE is not set"

command -v git >/dev/null 2>&1 || die preconditions "git not in PATH"

# gh carries the GitHub session. Without it the CVE and README collectors go
# blind, which is a finding rather than a crash - but say so out loud.
if ! command -v gh >/dev/null 2>&1 || ! gh auth token >/dev/null 2>&1; then
    log "WARNING: gh session not available, the GitHub collectors will be blind"
    notify "gh session expired: GitHub data not collected"
fi

cd "$REPO" || die preconditions "cd into the repo failed"

# --- collect -----------------------------------------------------------------
set -a
# shellcheck disable=SC1091
. "$REPO/.env" || die configuration "reading .env failed"
set +a

log "running the collectors"
if ! OUT="$("$PY" run.py 2>&1)"; then
    printf '%s\n' "$OUT" >> "$LOG"
    die collection "run.py returned an error"
fi
printf '%s\n' "$OUT" >> "$LOG"

SUMMARY="$(printf '%s' "$OUT" | /usr/bin/grep -E 'projects \|' | /usr/bin/tail -1)"
[ -n "$SUMMARY" ] || SUMMARY="summary not found in the output"

# --- publish the snapshot to git --------------------------------------------
# Only the snapshots directory. A blanket `git add -A` in an unattended job
# would sweep up whatever half-finished edit happens to be in the tree.
if [ -n "$(git status --porcelain -- data/snapshots)" ]; then
    git add data/snapshots || die git "git add failed"
    if ! git -c commit.gpgsign=false commit -q -m "Snapshot $(date -u +%Y-%m-%d) (scheduled run)

$SUMMARY" ; then
        die git "commit failed"
    fi
    # Rebase first: a run from another machine, or a commit made by hand,
    # would otherwise turn every later push into a rejection.
    if ! retry git pull -q --rebase --autostash origin main; then
        die git "rebase on origin/main failed: resolve by hand"
    fi
    if ! retry git push -q origin main; then
        die git "push failed: credentials or network"
    fi
    log "snapshot committed and pushed"
else
    log "no change to the snapshot: nothing to commit"
fi

# --- tell someone -------------------------------------------------------------
# After the push on purpose: an alert must not claim more than what got recorded.
# Not fatal: the run itself succeeded. Slack being down must not mark it failed.
if NOTIFIED="$("$PY" scripts/notify.py 2>&1)"; then
    log "alerts: $NOTIFIED"
else
    log "WARNING alerts: $NOTIFIED"
    notify "Slack alert not sent: check the log"
fi

log "OK - $SUMMARY"
heartbeat ok completed "$SUMMARY"
trim_log
exit 0
