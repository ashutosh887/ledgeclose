#!/usr/bin/env bash
# Delete exactly what deploy.sh and deploy_lambda.sh created: the App Runner service, the Lambda
# function (and its URL), the three IAM roles (with their inline policies) and the ECR repo (with its images).
# Required env: RESOURCE_PREFIX. Uses the AWS credentials in the shell.
set -euo pipefail

REGION="us-east-1"
export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION"
log() { printf '[teardown] %s\n' "$*" >&2; }
die() { printf '[teardown] ERROR: %s\n' "$*" >&2; exit 1; }

[ -n "${RESOURCE_PREFIX:-}" ] || die "export RESOURCE_PREFIX first"
aws sts get-caller-identity >/dev/null || die "no AWS credentials in this shell"

SERVICE_NAME="${RESOURCE_PREFIX}-app"
ECR_REPO="${RESOURCE_PREFIX}-ecr"
ACCESS_ROLE="${RESOURCE_PREFIX}-ecr-access-role"
INSTANCE_ROLE="${RESOURCE_PREFIX}-instance-role"
FUNCTION_NAME="${RESOURCE_PREFIX}-fn"
LAMBDA_ROLE="${RESOURCE_PREFIX}-lambda-role"

if [ "${1:-}" != "--yes" ]; then
  printf 'Delete App Runner service %s, Lambda %s, roles %s %s %s, ECR repo %s (all images) in %s? [y/N] ' \
    "$SERVICE_NAME" "$FUNCTION_NAME" "$ACCESS_ROLE" "$INSTANCE_ROLE" "$LAMBDA_ROLE" "$ECR_REPO" "$REGION"
  read -r ans
  [ "$ans" = "y" ] || [ "$ans" = "Y" ] || die "aborted"
fi

# 1. service first (it uses the roles)
ARN="$(aws apprunner list-services \
  --query "ServiceSummaryList[?ServiceName=='${SERVICE_NAME}'].ServiceArn | [0]" --output text)"
if [ -n "$ARN" ] && [ "$ARN" != "None" ]; then
  for _ in $(seq 1 60); do  # cannot delete while an operation runs
    st="$(aws apprunner describe-service --service-arn "$ARN" --query Service.Status --output text)"
    [ "$st" = "OPERATION_IN_PROGRESS" ] || break
    sleep 10
  done
  log "deleting service $SERVICE_NAME"
  aws apprunner delete-service --service-arn "$ARN" >/dev/null
  for _ in $(seq 1 60); do
    st="$(aws apprunner describe-service --service-arn "$ARN" --query Service.Status --output text 2>/dev/null || echo DELETED)"
    [ "$st" = "DELETED" ] && break
    sleep 10
  done
  log "service status: $st"
else
  log "no service $SERVICE_NAME"
fi

# 1b. Lambda function (its URL and resource policy go with it)
if aws lambda get-function --function-name "$FUNCTION_NAME" >/dev/null 2>&1; then
  aws lambda delete-function --function-name "$FUNCTION_NAME"
  log "deleted function $FUNCTION_NAME"
else
  log "no function $FUNCTION_NAME"
fi

# 2. roles: inline policies, then the role
delete_role() {
  local name="$1" p
  if ! aws iam get-role --role-name "$name" >/dev/null 2>&1; then log "no role $name"; return 0; fi
  for p in $(aws iam list-role-policies --role-name "$name" --query 'PolicyNames[]' --output text); do
    aws iam delete-role-policy --role-name "$name" --policy-name "$p"
  done
  for p in $(aws iam list-attached-role-policies --role-name "$name" --query 'AttachedPolicies[].PolicyArn' --output text); do
    aws iam detach-role-policy --role-name "$name" --policy-arn "$p"
  done
  aws iam delete-role --role-name "$name"
  log "deleted role $name"
}
delete_role "$ACCESS_ROLE"
delete_role "$INSTANCE_ROLE"
delete_role "$LAMBDA_ROLE"

# 3. ECR repo and its images
if aws ecr describe-repositories --repository-names "$ECR_REPO" >/dev/null 2>&1; then
  aws ecr delete-repository --repository-name "$ECR_REPO" --force >/dev/null
  log "deleted ECR repo $ECR_REPO"
else
  log "no ECR repo $ECR_REPO"
fi
log "done"
