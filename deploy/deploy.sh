#!/usr/bin/env bash
# Build the LedgeClose image, push it to ECR and create or update the App Runner service.
# Idempotent: safe to re-run; each run deploys a new image tag.
#
# Required env: RESOURCE_PREFIX, PROJECT_TAG_KEY, PROJECT_TAG_VALUE
# Optional env: IMAGE_TAG (default: UTC timestamp), SKIP_BUILD=1 (deploy an already-pushed IMAGE_TAG), APP_OFFLINE (1 = no model calls in the service),
#               APP_BUDGET_USD (default 1), AWS_RESOURCES_FILE (default out/aws_resources.json: the Verified
#               Permissions store and Bedrock Guardrail made by infra/setup_aws.py; without it the managed guards are off)
# AWS credentials: whatever the shell provides (AWS_PROFILE, an MFA session, ...).
set -euo pipefail

REGION="us-east-1"
export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"

log() { printf '[deploy] %s\n' "$*" >&2; }
die() { printf '[deploy] ERROR: %s\n' "$*" >&2; exit 1; }

# ------------------------------------------------------------------ 1. inputs
for v in RESOURCE_PREFIX PROJECT_TAG_KEY PROJECT_TAG_VALUE; do
  [ -n "${!v:-}" ] || die "export $v first (see deploy/README.md)"
done
[[ "$RESOURCE_PREFIX" =~ ^[a-z0-9][a-z0-9-]{1,30}$ ]] || die "RESOURCE_PREFIX must be lower-case letters, digits and '-' (2-31 chars)"
for c in aws python3; do command -v "$c" >/dev/null || die "$c not found on PATH"; done
if [ "${SKIP_BUILD:-0}" != 1 ]; then
  command -v docker >/dev/null || die "docker not found on PATH (or set SKIP_BUILD=1 with IMAGE_TAG)"
  docker buildx version >/dev/null 2>&1 || die "docker buildx is required"
fi

SERVICE_NAME="${RESOURCE_PREFIX}-app"
ECR_REPO="${RESOURCE_PREFIX}-ecr"
ACCESS_ROLE="${RESOURCE_PREFIX}-ecr-access-role"
INSTANCE_ROLE="${RESOURCE_PREFIX}-instance-role"
IMAGE_TAG="${IMAGE_TAG:-$(date -u +%Y%m%d%H%M%S)}"
APP_BUDGET_USD="${APP_BUDGET_USD:-1}"
APP_OFFLINE="${APP_OFFLINE:-0}"
AWS_RESOURCES_FILE="${AWS_RESOURCES_FILE:-$ROOT/out/aws_resources.json}"

# managed guards (Verified Permissions store, Bedrock Guardrail): ids only, no account id in the file
AVP_STORE_ID="" AVP_NAMESPACE="" GUARDRAIL_ID="" GUARDRAIL_VERSION="" AWS_RESOURCES_JSON=""
if [ -f "$AWS_RESOURCES_FILE" ]; then
  GUARDS_ENV="$(mktemp)"
  # written to a file, not eval "$(...)": macOS bash 3.2 misparses heredocs inside command substitution
  python3 - "$AWS_RESOURCES_FILE" > "$GUARDS_ENV" <<'PY'
import json, re, shlex, sys
d = json.load(open(sys.argv[1]))
avp, gr = d.get("avp") or {}, d.get("guardrail") or {}
vals = {"AVP_STORE_ID": avp.get("policy_store_id") or "", "AVP_NAMESPACE": avp.get("namespace") or "",
        "GUARDRAIL_ID": gr.get("id") or "", "GUARDRAIL_VERSION": str(gr.get("version") or "")}
for k, v in vals.items():
    if v and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", v):
        sys.exit(f"bad {k} in {sys.argv[1]}")
    print(f"{k}={shlex.quote(v)}")
slim = {"avp": {k: avp.get(k) for k in ("policy_store_id", "namespace", "policy_ids") if k in avp},
        "guardrail": {k: gr.get(k) for k in ("id", "version") if k in gr}}
print("AWS_RESOURCES_JSON=" + shlex.quote(json.dumps(slim, separators=(",", ":"))))
PY
  # shellcheck disable=SC1090
  . "$GUARDS_ENV"
  rm -f "$GUARDS_ENV"
fi

# ------------------------------------------------------------------ 2. account
ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)" \
  || die "no AWS credentials in this shell (MFA session expired?)"
REGISTRY="${ACCOUNT_ID}.dkr.ecr.${REGION}.amazonaws.com"
IMAGE_URI="${REGISTRY}/${ECR_REPO}:${IMAGE_TAG}"
log "service=${SERVICE_NAME} repo=${ECR_REPO} tag=${IMAGE_TAG}"

render() {  # render an IAM template, filling ${ACCOUNT_ID}, ${ECR_REPO}, ${AVP_STORE_ID}, ${GUARDRAIL_ID}
  sed -e "s|\${ACCOUNT_ID}|${ACCOUNT_ID}|g" -e "s|\${ECR_REPO}|${ECR_REPO}|g" \
      -e "s|\${AVP_STORE_ID}|${AVP_STORE_ID}|g" -e "s|\${GUARDRAIL_ID}|${GUARDRAIL_ID}|g" "$1"
}

# ------------------------------------------------------------------ 3. ECR repo
if aws ecr describe-repositories --repository-names "$ECR_REPO" >/dev/null 2>&1; then
  log "ECR repo exists"
else
  log "creating ECR repo"
  aws ecr create-repository --repository-name "$ECR_REPO" \
    --image-scanning-configuration scanOnPush=true \
    --image-tag-mutability IMMUTABLE \
    --tags "Key=${PROJECT_TAG_KEY},Value=${PROJECT_TAG_VALUE}" >/dev/null
fi
REPO_ARN="$(aws ecr describe-repositories --repository-names "$ECR_REPO" --query 'repositories[0].repositoryArn' --output text)"
aws ecr tag-resource --resource-arn "$REPO_ARN" --tags "Key=${PROJECT_TAG_KEY},Value=${PROJECT_TAG_VALUE}" >/dev/null

# ------------------------------------------------------------------ 4. build and push
if [ "${SKIP_BUILD:-0}" != 1 ]; then
  log "logging in to ECR"
  aws ecr get-login-password | docker login --username AWS --password-stdin "$REGISTRY" >/dev/null
  log "building linux/amd64 image and pushing ${IMAGE_TAG}"
fi
if [ "${SKIP_BUILD:-0}" = 1 ]; then
  log "SKIP_BUILD=1: using the image already pushed as ${IMAGE_TAG}"
  aws ecr describe-images --repository-name "$ECR_REPO" --image-ids "imageTag=${IMAGE_TAG}" >/dev/null \
    || die "no image ${IMAGE_TAG} in ${ECR_REPO}"
else
  docker buildx build --platform linux/amd64 --provenance=false -t "$IMAGE_URI" --push "$ROOT"
fi

# ------------------------------------------------------------------ 5. IAM roles
ensure_role() {  # name trust-file
  local name="$1" trust="$2"
  if aws iam get-role --role-name "$name" >/dev/null 2>&1; then
    aws iam update-assume-role-policy --role-name "$name" --policy-document "file://$trust" >/dev/null
  else
    log "creating role $name"
    aws iam create-role --role-name "$name" --assume-role-policy-document "file://$trust" \
      --description "LedgeClose App Runner role" \
      --tags "Key=${PROJECT_TAG_KEY},Value=${PROJECT_TAG_VALUE}" >/dev/null
    NEW_ROLE=1
  fi
  aws iam tag-role --role-name "$name" --tags "Key=${PROJECT_TAG_KEY},Value=${PROJECT_TAG_VALUE}" >/dev/null
}

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
NEW_ROLE=0
ensure_role "$ACCESS_ROLE" "$HERE/iam/apprunner-ecr-access-trust.json"
render "$HERE/iam/ecr-pull-policy.json" > "$TMP/ecr-pull.json"
aws iam put-role-policy --role-name "$ACCESS_ROLE" --policy-name "${RESOURCE_PREFIX}-ecr-pull" \
  --policy-document "file://$TMP/ecr-pull.json"

ensure_role "$INSTANCE_ROLE" "$HERE/iam/apprunner-instance-trust.json"
render "$HERE/iam/bedrock-invoke-policy.json" > "$TMP/bedrock.json"
aws iam put-role-policy --role-name "$INSTANCE_ROLE" --policy-name "${RESOURCE_PREFIX}-bedrock-invoke" \
  --policy-document "file://$TMP/bedrock.json"
if [ -n "$AVP_STORE_ID" ] && [ -n "$GUARDRAIL_ID" ]; then
  log "managed guards: Verified Permissions store and Bedrock Guardrail on"
  render "$HERE/iam/managed-guards-policy.json" > "$TMP/guards.json"
  aws iam put-role-policy --role-name "$INSTANCE_ROLE" --policy-name "${RESOURCE_PREFIX}-managed-guards" \
    --policy-document "file://$TMP/guards.json"
else
  log "managed guards: no ${AWS_RESOURCES_FILE##*/} (run infra/setup_aws.py); service runs the local guard only"
  aws iam delete-role-policy --role-name "$INSTANCE_ROLE" --policy-name "${RESOURCE_PREFIX}-managed-guards" 2>/dev/null || true
fi

ACCESS_ROLE_ARN="$(aws iam get-role --role-name "$ACCESS_ROLE" --query Role.Arn --output text)"
INSTANCE_ROLE_ARN="$(aws iam get-role --role-name "$INSTANCE_ROLE" --query Role.Arn --output text)"
if [ "$NEW_ROLE" = 1 ]; then log "waiting 15 s for new IAM roles to propagate"; sleep 15; fi

# ------------------------------------------------------------------ 6. App Runner service
service_arn() {
  aws apprunner list-services \
    --query "ServiceSummaryList[?ServiceName=='${SERVICE_NAME}'].ServiceArn | [0]" --output text
}
service_status() { aws apprunner describe-service --service-arn "$1" --query Service.Status --output text; }

wait_settled() {  # arn -> prints final status
  local arn="$1" st i
  for i in $(seq 1 120); do
    st="$(service_status "$arn" 2>/dev/null || echo DELETED)"
    case "$st" in OPERATION_IN_PROGRESS) sleep 10 ;; *) echo "$st"; return 0 ;; esac
    [ $((i % 6)) -eq 0 ] && log "still in progress ($((i * 10)) s)"
  done
  echo TIMEOUT
}

export IMAGE_URI ACCESS_ROLE_ARN INSTANCE_ROLE_ARN APP_BUDGET_USD APP_OFFLINE
export AVP_STORE_ID AVP_NAMESPACE GUARDRAIL_ID GUARDRAIL_VERSION AWS_RESOURCES_JSON
python3 - "$TMP/source.json" "$TMP/instance.json" "$TMP/health.json" <<'PY'
import json, os, sys
env = {"LEDGECLOSE_DATA": "/app/data/standin", "LEDGECLOSE_OUT": "/app/out/ui",
       "LEDGECLOSE_TRACES": "/app/traces", "LEDGECLOSE_BUDGET_USD": os.environ["APP_BUDGET_USD"],
       "AWS_REGION": "us-east-1", "AWS_DEFAULT_REGION": "us-east-1"}
if os.environ.get("APP_OFFLINE", "0") in {"1", "true", "yes"}:
    env["LEDGECLOSE_OFFLINE"] = "1"
for key, var in (("LEDGECLOSE_AVP_STORE", "AVP_STORE_ID"), ("LEDGECLOSE_AVP_NAMESPACE", "AVP_NAMESPACE"),
                 ("LEDGECLOSE_GUARDRAIL_ID", "GUARDRAIL_ID"), ("LEDGECLOSE_GUARDRAIL_VERSION", "GUARDRAIL_VERSION"),
                 ("LEDGECLOSE_AWS_RESOURCES", "AWS_RESOURCES_JSON")):
    if os.environ.get(var):
        env[key] = os.environ[var]
source = {"ImageRepository": {"ImageIdentifier": os.environ["IMAGE_URI"], "ImageRepositoryType": "ECR",
                              "ImageConfiguration": {"Port": "8080", "RuntimeEnvironmentVariables": env}},
          "AutoDeploymentsEnabled": False,
          "AuthenticationConfiguration": {"AccessRoleArn": os.environ["ACCESS_ROLE_ARN"]}}
instance = {"Cpu": "1 vCPU", "Memory": "2 GB", "InstanceRoleArn": os.environ["INSTANCE_ROLE_ARN"]}
# The app runs one full close before it binds the port; allow the longest App Runner permits (~400 s).
health = {"Protocol": "HTTP", "Path": "/", "Interval": 20, "Timeout": 20,
          "HealthyThreshold": 1, "UnhealthyThreshold": 20}
for path, obj in zip(sys.argv[1:], (source, instance, health)):
    open(path, "w").write(json.dumps(obj))
PY

ARN="$(service_arn)"
if [ -n "$ARN" ] && [ "$ARN" != "None" ]; then
  ST="$(wait_settled "$ARN")"
  if [ "$ST" = "CREATE_FAILED" ] || [ "$ST" = "DELETE_FAILED" ]; then
    log "service is $ST: deleting it so it can be recreated"
    aws apprunner delete-service --service-arn "$ARN" >/dev/null
    wait_settled "$ARN" >/dev/null
    ARN=""
  fi
fi

if [ -n "$ARN" ] && [ "$ARN" != "None" ]; then
  log "updating service"
  aws apprunner update-service --service-arn "$ARN" \
    --source-configuration "file://$TMP/source.json" \
    --instance-configuration "file://$TMP/instance.json" \
    --health-check-configuration "file://$TMP/health.json" >/dev/null
  aws apprunner tag-resource --resource-arn "$ARN" --tags "Key=${PROJECT_TAG_KEY},Value=${PROJECT_TAG_VALUE}" >/dev/null
else
  log "creating service"
  ARN="$(aws apprunner create-service --service-name "$SERVICE_NAME" \
    --source-configuration "file://$TMP/source.json" \
    --instance-configuration "file://$TMP/instance.json" \
    --health-check-configuration "file://$TMP/health.json" \
    --tags "Key=${PROJECT_TAG_KEY},Value=${PROJECT_TAG_VALUE}" \
    --query Service.ServiceArn --output text)"
fi

log "waiting for the service to reach RUNNING (first start runs one close, can take minutes)"
ST="$(wait_settled "$ARN")"
[ "$ST" = "RUNNING" ] || die "service ended in state $ST; see App Runner > ${SERVICE_NAME} > Logs (deployment and application logs in CloudWatch)"
# A failed update rolls back and still shows RUNNING: check the last operation itself.
OP="$(aws apprunner list-operations --service-arn "$ARN" --max-results 1 --query 'OperationSummaryList[0].Status' --output text)"
[ "$OP" = "SUCCEEDED" ] || die "last operation is $OP (the service kept its previous image); see the deployment logs"

URL="$(aws apprunner describe-service --service-arn "$ARN" --query Service.ServiceUrl --output text)"
log "RUNNING: image ${IMAGE_TAG}"
echo "https://${URL}"
