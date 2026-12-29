#!/usr/bin/env bash
# Installs the local pre-commit hook in one or more checkouts: every commit runs their
# scripts/check-not-ignored.sh, in the only place where a file hidden by .gitignore exists.
#
#   scripts/install_pre_commit.sh <checkout>...
#
# The hook is not versioned: a new clone needs this again, and the hygiene collector says so
# (pre_commit_missing). A repository with its own core.hooksPath keeps its hook there.
set -euo pipefail

fail() { echo "install_pre_commit: $*" >&2; exit 1; }

for target in "$@"; do
  [[ -x "$target/scripts/check-not-ignored.sh" ]] || fail "$target has no scripts/check-not-ignored.sh"
  [[ -z "$(git -C "$target" config core.hooksPath)" ]] || fail "$target has core.hooksPath: add the hook there"
  hook="$target/.git/hooks/pre-commit"
  if [[ -e "$hook" ]] && ! grep -q "install_pre_commit.sh" "$hook"; then
    fail "$hook exists and is not ours: merge it by hand"
  fi
  mkdir -p "$target/.git/hooks"
  printf '%s\n' '#!/bin/sh' '# Installed by Ephemeris, scripts/install_pre_commit.sh.' \
    'exec scripts/check-not-ignored.sh' > "$hook"
  chmod +x "$hook"
  echo "$target: pre-commit hook installed"
done
