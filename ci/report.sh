#!/usr/bin/env bash
# Run the CI check on a clean copy of HEAD and post the result to GitLab as the commit status
# (the tick next to the commit and an entry on the Pipelines tab). `make ship` runs it after every push.
# Why not a GitLab runner: the network filter in front of this GitLab refuses /api/v4/jobs/<id>/trace,
# the path a runner uploads its job log to, so every runner job aborts. The commit status API is allowed.
# Env (optional): GL_URL, GL_PROJECT, GL_TOKEN (default: the git credential helper's token for GL_URL).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
GL_URL="${GL_URL:?set GL_URL to the GitLab base URL}"
GL_PROJECT="${GL_PROJECT:?set GL_PROJECT to group/project}"
HOST="${GL_URL#https://}"
GL_TOKEN="${GL_TOKEN:-$(printf 'protocol=https\nhost=%s\n\n' "$HOST" | git credential fill | sed -n 's/^password=//p')}"
SHA="$(git rev-parse HEAD)"
API="$GL_URL/api/v4/projects/${GL_PROJECT//\//%2F}/statuses/$SHA"
post() {
  curl -sS -A "curl/8" -o /dev/null -w "[ci] $1 posted (%{http_code})\n" -X POST -H "PRIVATE-TOKEN: $GL_TOKEN" \
    --data-urlencode "state=$1" --data-urlencode "name=ci: tests + eval" --data-urlencode "ref=main" \
    --data-urlencode "description=$2" "$API"
}
mkdir -p out
LOG="$ROOT/out/ci-${SHA:0:8}.log"
WT="$(mktemp -d)/ci-${SHA:0:8}"
git worktree add -q --detach "$WT" "$SHA"
trap 'git -C "$ROOT" worktree remove --force "$WT" >/dev/null 2>&1 || true' EXIT
post running "unit tests and stand-in eval running"
START=$(date +%s)
if (cd "$WT" && bash ci/check.sh) >"$LOG" 2>&1; then
  T=$(( $(date +%s) - START ))
  post success "$(grep -Eo '[0-9]+ passed' "$LOG" | tail -1); stand-in eval: $(grep -Eo '"wrong_payments": [0-9]+' "$LOG" | head -1 | grep -Eo '[0-9]+$') wrong payments, planted $(grep -Eo '"planted": "[0-9/]+"' "$LOG" | head -1 | grep -Eo '[0-9]+/[0-9]+') caught; ${T}s"
else
  post failed "check failed: $(tail -1 "$LOG" | cut -c1-200)"
  exit 1
fi
