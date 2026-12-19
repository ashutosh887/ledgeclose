# Deploy

Runs the controller UI (`ledgeclose.app:app`) on AWS App Runner in us-east-1. The image holds no
real data: it generates the synthetic stand-in set at build time (`scripts/make_practice.py`)
and serves `/app/data/standin`.

## Before you start

- Docker Desktop running, with `docker buildx` (the script builds `linux/amd64` from any host).
- AWS CLI v2 and `python3` on PATH.
- AWS credentials in the shell (set `AWS_PROFILE` and refresh any MFA session first).
- Bedrock model access in us-east-1 for the models in `ledgeclose/llm.py`.

## Deploy

```bash
export RESOURCE_PREFIX=<prefix>          # lower case, e.g. myteam-ledgeclose
export PROJECT_TAG_KEY=<tag key>
export PROJECT_TAG_VALUE=<tag value>
# optional
export APP_OFFLINE=1                     # no model calls in the service (templates only)
export APP_BUDGET_USD=1                  # per-run model budget (default 1)
export IMAGE_TAG=<tag>                   # default: UTC timestamp (repo tags are immutable)

bash deploy/deploy.sh                    # prints the service URL on its last line
```

Re-running builds a new image tag and updates the service in place.

| Resource | Name |
|---|---|
| ECR repository | `${RESOURCE_PREFIX}-ecr` |
| App Runner service (1 vCPU, 2 GB, auto-deploy off) | `${RESOURCE_PREFIX}-app` |
| ECR access role (pulls from that one repo only) | `${RESOURCE_PREFIX}-ecr-access-role` |
| Instance role (Bedrock invoke, plus the two managed guards) | `${RESOURCE_PREFIX}-instance-role` |

All four carry the tag `${PROJECT_TAG_KEY}=${PROJECT_TAG_VALUE}`. The account id is read with
`aws sts get-caller-identity` at run time; the IAM templates in `deploy/iam/` hold placeholders only.

## Instance role

`deploy/iam/bedrock-invoke-policy.json` allows `bedrock:InvokeModel` and
`bedrock:InvokeModelWithResponseStream` (these also authorize `Converse` and `ConverseStream`) on:

- foundation models and inference profiles in us-east-1;
- foundation models in other `us-*` regions only when the call goes through a us-east-1 inference
  profile in this account. The `us.anthropic.*` profiles the app uses route requests to other US
  regions, and Bedrock checks the model ARN in the region that serves the request.

`deploy/iam/managed-guards-policy.json` (attached when `out/aws_resources.json` exists, made by
`infra/setup_aws.py`) adds two actions, each on one resource:

- `verifiedpermissions:IsAuthorized` on the LedgeClose policy store (the AVP co-sign of every payment);
- `bedrock:ApplyGuardrail` on the LedgeClose guardrail (the invoice-text screen).

`deploy.sh` reads the store id, namespace, policy-id map and guardrail id/version from that file
and passes them to the service as `LEDGECLOSE_AVP_STORE`, `LEDGECLOSE_AVP_NAMESPACE`,
`LEDGECLOSE_GUARDRAIL_ID`, `LEDGECLOSE_GUARDRAIL_VERSION` and `LEDGECLOSE_AWS_RESOURCES` (the JSON,
so AVP's determining policies map back to the `@id` names). Point `AWS_RESOURCES_FILE` elsewhere
to override. Without the file the service runs the in-process Cedar guard only.

Nothing else: no S3, no DynamoDB, no logs API (App Runner ships stdout to CloudWatch itself).

## Check it

```bash
curl -s https://<url>/api/summary | python3 -m json.tool
```

The app runs one full close at startup, before it opens port 8080. With model calls on, that can
take minutes; the health check allows the App Runner maximum (20 s x 20 = about 400 s). If the
first deploy fails on health checks, deploy with `APP_OFFLINE=1`.

Run state (sign-offs, traces) lives on the instance's disk and is lost on every redeploy.

## Tear down

```bash
RESOURCE_PREFIX=<prefix> bash deploy/teardown.sh        # asks first; --yes to skip
```

Deletes the App Runner service, the Lambda function and its URL, the three roles with their inline
policies, and the ECR repo with its images.

## Local test

```bash
docker build -t ledgeclose:local .
docker run --rm -p 8080:8080 -e LEDGECLOSE_OFFLINE=1 ledgeclose:local
curl -s localhost:8080/api/summary
```

## Fallback: Lambda function URL

If the account cannot create App Runner services (for example an organization policy denies
`apprunner:CreateService`), run the same image on Lambda:

```bash
bash deploy/deploy_lambda.sh             # same env vars as deploy.sh; prints the function URL
```

It creates `${RESOURCE_PREFIX}-fn` (2048 MB, 300 s timeout, 2 GB `/tmp`, x86_64) from the same ECR
image, the role `${RESOURCE_PREFIX}-lambda-role` (the Bedrock and managed-guard policies above, plus
writes to its own log group only) and a public function URL (auth NONE). The image already carries
the AWS Lambda Web Adapter, which is inert outside Lambda. Run output goes to `/tmp`.

A cold start runs the close before the first response (about 20 s on the 2,000-invoice set with
the managed guards on); state (sign-offs, traces) is per instance and lost when it is recycled.

## No Docker on the build machine

Build the image anywhere that has Docker (another laptop, a cloud VM, AWS CloudShell has Docker
in some regions), run `deploy.sh` there with the same three env vars, or push the image to
`${RESOURCE_PREFIX}-ecr` from there and run `SKIP_BUILD=1 IMAGE_TAG=<tag> bash deploy/deploy.sh`
on this machine (no Docker needed for that step).
