#!/bin/bash
# Commits data/snapshots and pushes main. Called by scheduled_run.sh; kept apart so the
# git logic runs in tests against a throwaway repository (tests/test_publish_snapshot.py).
#
#   scripts/publish_snapshot.sh <repo> <commit message>
#
# The job runs in the checkout you work in, so it must never take your work with it:
#   - only on main: on another branch a rebase would rewrite your branch, and a push of
#     main would leave the snapshot behind while claiming it went out;
#   - only with an empty index: whatever you staged is yours, not the job's;
#   - the commit names its path (-- data/snapshots), so nothing else can ride along;
#   - no --autostash: if origin/main moved and the tree has uncommitted edits, the push
#     waits for the next run instead of stashing someone's work unattended;
#   - only to a private repository: snapshots hold account ids, costs and findings, so
#     the push happens only if GitHub answers exactly `true` to "is origin private?".
#     A public repository, a missing gh, a network error: all skip the push.
#
# Exit codes: 0 done (or nothing to commit), 2 skipped on purpose (reason on stdout),
# 1 failure (reason on stdout). Git's own output goes to stderr.

set -uo pipefail

repo="${1:?repo}"
message="${2:?commit message}"
sleep_unit="${PUBLISH_RETRY_SLEEP:-15}"

say() { printf '%s\n' "$*"; }

retry() {
    # GitHub answers 500 now and then: about 90 seconds before giving up.
    local attempt
    for attempt in 1 2 3 4; do
        "$@" >&2 && return 0
        [ "$attempt" -lt 4 ] && /bin/sleep $((attempt * sleep_unit))
    done
    return 1
}

cd "$repo" || { say "cd into $repo failed"; exit 1; }

branch="$(git branch --show-current)"
if [ "$branch" != "main" ]; then
    say "snapshot not committed: checkout on ${branch:-a detached HEAD}, not on main"
    exit 2
fi
if ! git diff --cached --quiet; then
    say "snapshot not committed: the index holds staged changes that are not the job's"
    exit 2
fi

committed=""
if [ -n "$(git status --porcelain -- data/snapshots)" ]; then
    git add -- data/snapshots >&2 || { say "git add failed"; exit 1; }
    git -c commit.gpgsign=false commit -q -m "$message" -- data/snapshots >&2 ||
        { say "commit failed"; exit 1; }
    committed=1
fi

retry git fetch -q origin main || { say "fetch failed: credentials or network"; exit 1; }
if [ -z "$(git rev-list origin/main..HEAD)" ]; then
    say "no change to the snapshot: nothing to push"
    exit 0
fi
# Owner and repo from origin as configured (not as rewritten by url.*.insteadOf), and
# only characters GitHub allows, so nothing else reaches the gh command line.
origin_url="$(git config --get remote.origin.url)"
if [[ ! "$origin_url" =~ github\.com[:/]([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)$ ]]; then
    say "push skipped: origin is not a GitHub repository, so it cannot be confirmed private"
    exit 2
fi
slug="${BASH_REMATCH[1]}/${BASH_REMATCH[2]%.git}"
private="$(gh api "repos/$slug" --jq .private 2>/dev/null)"
if [ "$private" != "true" ]; then
    say "push skipped: GitHub did not confirm that $slug is private (public, gh missing or error)"
    exit 2
fi
if ! git merge-base --is-ancestor origin/main HEAD; then
    # Someone pushed main from elsewhere. Rebase only on a clean tree.
    if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
        say "push postponed: origin/main moved on and there are uncommitted changes"
        exit 2
    fi
    git rebase -q origin/main >&2 || {
        git rebase --abort >/dev/null 2>&1
        say "rebase on origin/main failed: resolve by hand"
        exit 1
    }
fi
retry git push -q origin main || { say "push failed: credentials or network"; exit 1; }
if [ -n "$committed" ]; then
    say "snapshot committed and pushed"
else
    say "no new snapshot: pushed the local commits of main"
fi
