#!/usr/bin/env bash
# Post a commit status to GitLab: ci/status.sh <running|success|failed> <description>
# Needs GL_URL, GL_PID, CI_SHA, GL_TOKEN (CodeBuild sets them; see infra/setup_ci.py).
set -euo pipefail
LINK="https://${AWS_REGION:-us-east-1}.console.aws.amazon.com/codesuite/codebuild/projects/${CODEBUILD_BUILD_ID%%:*}/build/${CODEBUILD_BUILD_ID:-local}/log"
curl -sS -o /dev/null -w "[status] $1 %{http_code}\n" -X POST -H "PRIVATE-TOKEN: $GL_TOKEN" \
  --data-urlencode "state=$1" --data-urlencode "name=ci: tests + eval" --data-urlencode "ref=main" \
  --data-urlencode "target_url=$LINK" --data-urlencode "description=$2" \
  "$GL_URL/api/v4/projects/$GL_PID/statuses/$CI_SHA"
