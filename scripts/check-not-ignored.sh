#!/usr/bin/env bash
# Fails if any source file is excluded by .gitignore.
#
# .gitignore carries deliberately blunt patterns for sensitive files — *secret*, *password*,
# *.key, .env* — and they match on the name alone, anywhere in the tree, folders included.
# git add skips such a file without a word, so code can be "committed" without ever reaching
# the repository. This check is what notices.
#
# Run it before committing. In CI it runs first, but a clone cannot contain what was never
# committed: there the clean-clone tests and terraform validate are what catch it.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

roots=()
for path in artifact collectors core lambda infra rules registry examples inbox security \
            scripts tests docs .github run.py requirements.txt; do
  [[ -e "$path" ]] && roots+=("$path")
done

offenders=$(
  find "${roots[@]}" \
    \( -name '*.py' -o -name '*.sh' -o -name '*.tf' -o -name '*.tmpl' -o -name '*.html' \
       -o -name '*.json' -o -name '*.yml' -o -name '*.yaml' -o -name '*.md' -o -name '*.plist' \
       -o -name '*.example' -o -name '*.txt' -o -name 'pre-push' \) \
    -not -path '*/.terraform/*' -not -path '*/__pycache__/*' 2>/dev/null \
  | sort \
  | while IFS= read -r file; do
      if git check-ignore -q "$file" 2>/dev/null; then
        printf '  %s   matched by: %s\n' "$file" "$(git check-ignore -v "$file" | cut -f1)"
      fi
    done
)

if [ -n "$offenders" ]; then
  echo "These source files are excluded by .gitignore and would never reach the repository:" >&2
  echo >&2
  echo "$offenders" >&2
  echo >&2
  echo "Rename them. Do not add a .gitignore exception: the sensitive-file patterns stay blunt" >&2
  echo "on purpose, and an exception is how one of them quietly stops protecting something." >&2
  echo >&2
  echo 'Avoid "secret", "password" and "key" in any file OR DIRECTORY name; use "credential".' >&2
  exit 1
fi

# The opposite mistake, the one CI can see: a file .gitignore excludes, forced in with git add -f.
forced=$(git ls-files -ci --exclude-standard)
if [ -n "$forced" ]; then
  printf 'Tracked although .gitignore excludes them:\n%s\n' "$forced" >&2
  exit 1
fi

echo "No source file is gitignored."
