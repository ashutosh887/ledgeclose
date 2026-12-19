# AWS guard layer

Two AWS-managed checks run next to the local guards:

| Resource | What it does | Called from |
|---|---|---|
| Amazon Verified Permissions policy store `${RESOURCE_PREFIX}-pay-guard` | Evaluates the same Cedar policies as `policies/pay.cedar` (one static policy per `@id`, STRICT schema validation) | `ledgeclose.aws_guards.avp_authorize(ctx)` |
| Bedrock guardrail `${RESOURCE_PREFIX}-invoice-text` | `ApplyGuardrail` on invoice text: PROMPT_ATTACK filter at HIGH on input, plus a "payment instruction" denied topic | `ledgeclose.aws_guards.guardrail_screen(text)` |

Each one is a second opinion and never replaces the local guard. When it is offline, unconfigured or fails, it returns `None`, and `None` never counts as allow.

## Set up

```bash
export AWS_PROFILE=...            # optional; otherwise the default credential chain
export RESOURCE_PREFIX=...        # resource name prefix
export PROJECT_TAG_KEY=... PROJECT_TAG_VALUE=...   # optional tag on both resources
uv run python infra/setup_aws.py                 # create or update, then two smoke calls each
uv run python infra/setup_aws.py --teardown      # delete both
```

Region is always us-east-1. You can run the script again safely: it finds the store by description and the guardrail by name, updates them in place, and creates a new guardrail version only when the config changes. It writes the ids to `out/aws_resources.json` (git-ignored, no ARNs). You can override them at runtime with `LEDGECLOSE_AVP_STORE`, `LEDGECLOSE_AVP_NAMESPACE`, `LEDGECLOSE_GUARDRAIL_ID` and `LEDGECLOSE_GUARDRAIL_VERSION`. Set `LEDGECLOSE_OFFLINE=1` to turn both off.

## IAM

Setup and teardown:

```
verifiedpermissions:ListPolicyStores, CreatePolicyStore, DeletePolicyStore, PutSchema,
  ListPolicies, CreatePolicy, UpdatePolicy, DeletePolicy, IsAuthorized, TagResource
bedrock:ListGuardrails, CreateGuardrail, UpdateGuardrail, GetGuardrail,
  CreateGuardrailVersion, DeleteGuardrail, ApplyGuardrail, TagResource
```

Runtime only: `verifiedpermissions:IsAuthorized` on the policy store, `bedrock:ApplyGuardrail` on the guardrail.

## CI on every GitLab push

`infra/setup_ci.py` (with `--teardown`) adds a GitLab push webhook on `main` that calls a small Lambda (`${RESOURCE_PREFIX}-ci-hook`, checks the webhook secret), which starts the CodeBuild project `${RESOURCE_PREFIX}-ci`. The build clones that commit, runs `ci/check.sh` (unit tests, then the stand-in eval, which fails on any wrong payment) and posts `running`, then `success` or `failed`, as the GitLab commit status. Its GitLab token is a 7-day project access token kept only in SSM Parameter Store.
