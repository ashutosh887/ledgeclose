#!/usr/bin/env bash
# Ship the current commit: push to every remote, then redeploy the live service from a clean copy of HEAD
# in the background, so the live link always matches main. Uncommitted work never reaches the image.
#
# Required env: the same as deploy_lambda.sh (RESOURCE_PREFIX, PROJECT_TAG_KEY, PROJECT_TAG_VALUE, AWS credentials).
# Optional env: CASH_OUT (cash close output to serve), SHIP_ENV_FILE (a file with export lines for the
#               LEDGECLOSE_NOTIFY_EMAIL / LEDGECLOSE_EMAIL_KEY / LEDGECLOSE_PUBLIC_URL settings; only those are read).
# Log: out/deploy.log. A second ship while one is running waits for it, then deploys the newest commit.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
[ -z "$(git status --porcelain --untracked-files=no)" ] || { echo "[ship] commit first: tracked files have changes" >&2; exit 1; }
for r in $(git remote); do git push -q "$r" HEAD:main && echo "[ship] pushed $(git rev-parse --short HEAD) to $r"; done

mkdir -p out
LOG="$ROOT/out/deploy.log"
(
  LOCK="$ROOT/out/.deploy.lock"
  until mkdir "$LOCK" 2>/dev/null; do sleep 10; done   # one deploy at a time; the next waits
  trap 'rmdir "$LOCK" 2>/dev/null || true' EXIT
  SHA="$(git rev-parse --short HEAD)"
  WT="$(mktemp -d)/ledgeclose-$SHA"
  git worktree add -q --detach "$WT" HEAD
  trap 'git -C "$ROOT" worktree remove --force "$WT" >/dev/null 2>&1 || true; rmdir "$LOCK" 2>/dev/null || true' EXIT
  if [ -n "${SHIP_ENV_FILE:-}" ] && [ -f "$SHIP_ENV_FILE" ]; then
    eval "$(grep -E '^export (LEDGECLOSE_NOTIFY_EMAIL|LEDGECLOSE_EMAIL_KEY|LEDGECLOSE_PUBLIC_URL)=' "$SHIP_ENV_FILE")"
  fi
  export LEDGECLOSE_EMAIL_ON_RUN="${LEDGECLOSE_EMAIL_ON_RUN:-0}"
  echo "[ship] $(date '+%H:%M:%S') deploying $SHA"
  AWS_RESOURCES_FILE="${AWS_RESOURCES_FILE:-$ROOT/out/aws_resources.json}" bash "$WT/deploy/deploy_lambda.sh"
  echo "[ship] $(date '+%H:%M:%S') live on $SHA"
) >>"$LOG" 2>&1 &
( bash "$ROOT/ci/report.sh" >"$ROOT/out/ci.log" 2>&1 || true ) &
echo "[ship] deploy running in the background: tail -f out/deploy.log"
echo "[ship] CI running on this commit; its result is posted to GitLab: tail -f out/ci.log"
