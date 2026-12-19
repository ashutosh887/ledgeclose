#!/usr/bin/env bash
# Fallback to deploy.sh: run the same image as a Lambda function behind a public function URL.
# Use it when App Runner cannot be used in the account. Idempotent: each run pushes a new image tag.
#
# Required env: RESOURCE_PREFIX, PROJECT_TAG_KEY, PROJECT_TAG_VALUE
# Optional env: IMAGE_TAG (default: UTC timestamp), SKIP_BUILD=1 (reuse a pushed IMAGE_TAG), APP_OFFLINE=1,
#               CASH_OUT=<dir> (a cash close output folder to serve on the Cash screens; staged for the build only),
#               APP_BUDGET_USD (default 1), AWS_RESOURCES_FILE (default out/aws_resources.json)
set -euo pipefail

REGION="us-east-1"
export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
log() { printf '[deploy-lambda] %s\n' "$*" >&2; }
die() { printf '[deploy-lambda] ERROR: %s\n' "$*" >&2; exit 1; }

for v in RESOURCE_PREFIX PROJECT_TAG_KEY PROJECT_TAG_VALUE; do
  [ -n "${!v:-}" ] || die "export $v first (see deploy/README.md)"
done
[[ "$RESOURCE_PREFIX" =~ ^[a-z0-9][a-z0-9-]{1,30}$ ]] || die "RESOURCE_PREFIX must be lower-case letters, digits and '-'"
for c in aws python3; do command -v "$c" >/dev/null || die "$c not found on PATH"; done

FUNCTION_NAME="${RESOURCE_PREFIX}-fn"
ECR_REPO="${RESOURCE_PREFIX}-ecr"
ROLE="${RESOURCE_PREFIX}-lambda-role"
IMAGE_TAG="${IMAGE_TAG:-$(date -u +%Y%m%d%H%M%S)}"
APP_BUDGET_USD="${APP_BUDGET_USD:-1}"
APP_OFFLINE="${APP_OFFLINE:-0}"
AWS_RESOURCES_FILE="${AWS_RESOURCES_FILE:-$ROOT/out/aws_resources.json}"
TAGS="${PROJECT_TAG_KEY}=${PROJECT_TAG_VALUE}"

TMP="$(mktemp -d)"
CASH_STAGE="$ROOT/cash_snapshot"
trap 'rm -rf "$TMP"; find "$CASH_STAGE" -mindepth 1 ! -name .gitkeep -delete 2>/dev/null || true' EXIT

# ------------------------------------------------------------------ managed guard ids (no account id)
AVP_STORE_ID="" AVP_NAMESPACE="" GUARDRAIL_ID="" GUARDRAIL_VERSION="" AWS_RESOURCES_JSON=""
if [ -f "$AWS_RESOURCES_FILE" ]; then
  python3 - "$AWS_RESOURCES_FILE" > "$TMP/guards.env" <<'PY'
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
  # shellcheck disable=SC1091
  . "$TMP/guards.env"
fi

ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)" || die "no AWS credentials (MFA session expired?)"
REGISTRY="${ACCOUNT_ID}.dkr.ecr.${REGION}.amazonaws.com"
IMAGE_URI="${REGISTRY}/${ECR_REPO}:${IMAGE_TAG}"
log "function=${FUNCTION_NAME} repo=${ECR_REPO} tag=${IMAGE_TAG}"

render() {
  sed -e "s|\${ACCOUNT_ID}|${ACCOUNT_ID}|g" -e "s|\${ECR_REPO}|${ECR_REPO}|g" \
      -e "s|\${AVP_STORE_ID}|${AVP_STORE_ID}|g" -e "s|\${GUARDRAIL_ID}|${GUARDRAIL_ID}|g" \
      -e "s|\${FUNCTION_NAME}|${FUNCTION_NAME}|g" -e "s|\${MEMORY_TABLE}|${MEMORY_TABLE:-}|g" "$1"
}

# ------------------------------------------------------------------ ECR repo, build, push
if ! aws ecr describe-repositories --repository-names "$ECR_REPO" >/dev/null 2>&1; then
  log "creating ECR repo"
  aws ecr create-repository --repository-name "$ECR_REPO" --image-scanning-configuration scanOnPush=true \
    --image-tag-mutability IMMUTABLE --tags "Key=${PROJECT_TAG_KEY},Value=${PROJECT_TAG_VALUE}" >/dev/null
fi
if [ "${SKIP_BUILD:-0}" = 1 ]; then
  aws ecr describe-images --repository-name "$ECR_REPO" --image-ids "imageTag=${IMAGE_TAG}" >/dev/null \
    || die "no image ${IMAGE_TAG} in ${ECR_REPO}"
else
  command -v docker >/dev/null || die "docker not found (or SKIP_BUILD=1 with IMAGE_TAG)"
  aws ecr get-login-password | docker login --username AWS --password-stdin "$REGISTRY" >/dev/null
  find "$CASH_STAGE" -mindepth 1 ! -name .gitkeep -delete 2>/dev/null || true
  if [ -n "${CASH_OUT:-}" ]; then
    [ -f "$CASH_OUT/summary.json" ] || die "CASH_OUT=$CASH_OUT has no summary.json (run the cash close first)"
    mkdir -p "$CASH_STAGE"
    for f in summary.json sources.json orders.csv hops.csv explanations.json; do
      [ -f "$CASH_OUT/$f" ] && cp "$CASH_OUT/$f" "$CASH_STAGE/"
    done
    log "serving cash close output from $CASH_OUT ($(du -sh "$CASH_STAGE" | cut -f1))"
  fi
  log "building linux/amd64 image and pushing ${IMAGE_TAG}"
  docker buildx build --platform linux/amd64 --provenance=false -t "$IMAGE_URI" --push "$ROOT"
fi

# ------------------------------------------------------------------ execution role
NEW_ROLE=0
if aws iam get-role --role-name "$ROLE" >/dev/null 2>&1; then
  aws iam update-assume-role-policy --role-name "$ROLE" --policy-document "file://$HERE/iam/lambda-trust.json" >/dev/null
else
  log "creating role $ROLE"
  aws iam create-role --role-name "$ROLE" --assume-role-policy-document "file://$HERE/iam/lambda-trust.json" \
    --description "LedgeClose Lambda role" --tags "Key=${PROJECT_TAG_KEY},Value=${PROJECT_TAG_VALUE}" >/dev/null
  NEW_ROLE=1
fi
render "$HERE/iam/bedrock-invoke-policy.json" > "$TMP/bedrock.json"
aws iam put-role-policy --role-name "$ROLE" --policy-name "${RESOURCE_PREFIX}-bedrock-invoke" --policy-document "file://$TMP/bedrock.json"
render "$HERE/iam/lambda-logs-policy.json" > "$TMP/logs.json"
aws iam put-role-policy --role-name "$ROLE" --policy-name "${RESOURCE_PREFIX}-logs" --policy-document "file://$TMP/logs.json"
if [ -n "$AVP_STORE_ID" ] && [ -n "$GUARDRAIL_ID" ]; then
  log "managed guards: Verified Permissions store and Bedrock Guardrail on"
  render "$HERE/iam/managed-guards-policy.json" > "$TMP/guards.json"
  aws iam put-role-policy --role-name "$ROLE" --policy-name "${RESOURCE_PREFIX}-managed-guards" --policy-document "file://$TMP/guards.json"
else
  log "managed guards: no ${AWS_RESOURCES_FILE##*/}; local guard only"
fi
if [ -n "${LEDGECLOSE_NOTIFY_EMAIL:-}" ]; then
  log "close by email: SES send on"
  render "$HERE/iam/ses-send-policy.json" > "$TMP/ses.json"
  aws iam put-role-policy --role-name "$ROLE" --policy-name "${RESOURCE_PREFIX}-ses-send" --policy-document "file://$TMP/ses.json"
  # email links work once across all instances: used tokens go to the memory table with a conditional put
  MEMORY_TABLE="${MEMORY_TABLE:-${RESOURCE_PREFIX}-memory}"
  if aws dynamodb describe-table --table-name "$MEMORY_TABLE" >/dev/null 2>&1; then
    render "$HERE/iam/token-table-policy.json" > "$TMP/tokens.json"
    aws iam put-role-policy --role-name "$ROLE" --policy-name "${RESOURCE_PREFIX}-email-tokens" --policy-document "file://$TMP/tokens.json"
    LEDGECLOSE_TOKEN_TABLE="$MEMORY_TABLE"
  fi
fi
export LEDGECLOSE_TOKEN_TABLE="${LEDGECLOSE_TOKEN_TABLE:-}"
# warm fan-out: the warm event invokes the function in parallel so several instances stay warm
render "$HERE/iam/self-invoke-policy.json" > "$TMP/selfinvoke.json"
aws iam put-role-policy --role-name "$ROLE" --policy-name "${RESOURCE_PREFIX}-warm-fanout" --policy-document "file://$TMP/selfinvoke.json"
ROLE_ARN="$(aws iam get-role --role-name "$ROLE" --query Role.Arn --output text)"
if [ "$NEW_ROLE" = 1 ]; then log "waiting 15 s for the new role to propagate"; sleep 15; fi

# ------------------------------------------------------------------ function
export LEDGECLOSE_NOTIFY_EMAIL LEDGECLOSE_EMAIL_KEY LEDGECLOSE_PUBLIC_URL LEDGECLOSE_EMAIL_ON_RUN
export APP_BUDGET_USD APP_OFFLINE AVP_STORE_ID AVP_NAMESPACE GUARDRAIL_ID GUARDRAIL_VERSION AWS_RESOURCES_JSON
python3 - "$TMP/env.json" <<'PY'
import json, os, sys
env = {"LEDGECLOSE_DATA": "/app/data/standin", "LEDGECLOSE_OUT": "/tmp/out/ui",
       "LEDGECLOSE_TRACES": "/tmp/traces", "LEDGECLOSE_BUDGET_USD": os.environ["APP_BUDGET_USD"],
       "PORT": "8080", "AWS_LWA_READINESS_CHECK_PATH": "/", "AWS_LWA_ASYNC_INIT": "true"}
if os.environ.get("APP_OFFLINE", "0") in {"1", "true", "yes"}:
    env["LEDGECLOSE_OFFLINE"] = "1"
for key, var in (("LEDGECLOSE_AVP_STORE", "AVP_STORE_ID"), ("LEDGECLOSE_AVP_NAMESPACE", "AVP_NAMESPACE"),
                 ("LEDGECLOSE_GUARDRAIL_ID", "GUARDRAIL_ID"), ("LEDGECLOSE_GUARDRAIL_VERSION", "GUARDRAIL_VERSION"),
                 ("LEDGECLOSE_AWS_RESOURCES", "AWS_RESOURCES_JSON"),
                 # close by email: recipient, link signing key, public link, send after each run
                 ("LEDGECLOSE_NOTIFY_EMAIL", "LEDGECLOSE_NOTIFY_EMAIL"), ("LEDGECLOSE_EMAIL_KEY", "LEDGECLOSE_EMAIL_KEY"),
                 ("LEDGECLOSE_PUBLIC_URL", "LEDGECLOSE_PUBLIC_URL"), ("LEDGECLOSE_EMAIL_ON_RUN", "LEDGECLOSE_EMAIL_ON_RUN"), ("LEDGECLOSE_TOKEN_TABLE", "LEDGECLOSE_TOKEN_TABLE")):
    if os.environ.get(var):
        env[key] = os.environ[var]
open(sys.argv[1], "w").write(json.dumps({"Variables": env}))
PY

wait_ready() { aws lambda wait function-updated-v2 --function-name "$FUNCTION_NAME" 2>/dev/null \
  || aws lambda wait function-updated --function-name "$FUNCTION_NAME"; }

if aws lambda get-function --function-name "$FUNCTION_NAME" >/dev/null 2>&1; then
  log "updating function"
  aws lambda update-function-code --function-name "$FUNCTION_NAME" --image-uri "$IMAGE_URI" >/dev/null
  wait_ready
  aws lambda update-function-configuration --function-name "$FUNCTION_NAME" --role "$ROLE_ARN" \
    --memory-size 4096 --timeout 300 --ephemeral-storage Size=2048 \
    --environment "file://$TMP/env.json" >/dev/null
else
  log "creating function"
  for i in 1 2 3; do  # a brand-new role can take a little longer to be assumable by Lambda
    if aws lambda create-function --function-name "$FUNCTION_NAME" --package-type Image \
        --code "ImageUri=${IMAGE_URI}" --role "$ROLE_ARN" --architectures x86_64 \
        --memory-size 4096 --timeout 300 --ephemeral-storage Size=2048 \
        --environment "file://$TMP/env.json" --tags "$TAGS" >/dev/null; then break; fi
    [ "$i" = 3 ] && die "create-function failed"
    log "retrying create-function in 15 s"; sleep 15
  done
fi
wait_ready
FN_ARN="$(aws lambda get-function --function-name "$FUNCTION_NAME" --query Configuration.FunctionArn --output text)"
aws lambda tag-resource --resource "$FN_ARN" --tags "$TAGS" >/dev/null

# ------------------------------------------------------------------ public function URL
if ! aws lambda get-function-url-config --function-name "$FUNCTION_NAME" >/dev/null 2>&1; then
  log "creating function URL"
  aws lambda create-function-url-config --function-name "$FUNCTION_NAME" --auth-type NONE >/dev/null
fi
aws lambda add-permission --function-name "$FUNCTION_NAME" --statement-id public-url \
  --action lambda:InvokeFunctionUrl --principal "*" --function-url-auth-type NONE >/dev/null 2>&1 || true
aws lambda add-permission --function-name "$FUNCTION_NAME" --statement-id public-url-invoke \
  --action lambda:InvokeFunction --principal "*" --invoked-via-function-url >/dev/null 2>&1 || true

URL="$(aws lambda get-function-url-config --function-name "$FUNCTION_NAME" --query FunctionUrl --output text)"
# CloudFront (infra/setup_cdn.py) caches /help/* images under fixed names: drop them so the new ones show.
CDN_ID="$(python3 -c "import json,sys;print(json.load(open(sys.argv[1])).get('cdn_id',''))" "$AWS_RESOURCES_FILE" 2>/dev/null || true)"
if [ -n "$CDN_ID" ]; then
  aws cloudfront create-invalidation --distribution-id "$CDN_ID" --paths "/help/*" "/" >/dev/null && log "CloudFront: /help/* invalidated"
fi
log "ready: image ${IMAGE_TAG} (first request after idle runs one close: allow up to a minute)"
echo "${URL%/}"
