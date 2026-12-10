#!/usr/bin/env bash
# Used by the `changes` job in .github/workflows/ci.yml: decides which sides of the app a run
# must check. Writes backend=, frontend= and full= (true/false) to $GITHUB_OUTPUT.
#   backend  - anything outside frontend-react/ that isn't documentation
#   frontend - anything under frontend-react/
#   full     - also run the SQLite suite + coverage floor (label `full-ci`, or not a PR)
# A change to the CI setup itself checks both sides. Outside a PR everything runs.
set -euo pipefail
out="${GITHUB_OUTPUT:-/dev/stdout}"
if [ "${EVENT:-}" != "pull_request" ]; then
  printf 'backend=true\nfrontend=true\nfull=true\n' >> "$out"; exit 0
fi
files="$(git diff --name-only "$BASE...$HEAD")"
echo "changed files:"; echo "$files" | sed 's/^/  /'
backend=false; frontend=false
while IFS= read -r f; do
  [ -z "$f" ] && continue
  case "$f" in
    .github/workflows/*|scripts/ci_changes.sh) backend=true; frontend=true ;;
    frontend-react/*) frontend=true ;;
    *.md|docs/*|reports/*|research_notes/*) ;;
    *) backend=true ;;
  esac
done <<< "$files"
full=false; [ "${FULL_LABEL:-false}" = "true" ] && full=true
printf 'backend=%s\nfrontend=%s\nfull=%s\n' "$backend" "$frontend" "$full" | tee -a "$out"
