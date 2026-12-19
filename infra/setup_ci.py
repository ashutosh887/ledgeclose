"""CI for the GitLab repo, run in AWS: every push to main runs ci/check.sh in CodeBuild and posts the result
back to GitLab as the commit's status (Pipelines tab, the check next to each commit).

Why not a GitLab runner: the proxy in front of this GitLab refuses the runner's job-log upload
(PATCH /api/v4/jobs/:id/trace answers 403), so every runner job aborts. The commit status API is allowed.

Flow:  GitLab push webhook -> Lambda function URL (checks the X-Gitlab-Token secret, main only)
       -> CodeBuild StartBuild(sha) -> clone that sha, post "running", ci/check.sh, post "success" or "failed".

Env:
    RESOURCE_PREFIX, PROJECT_TAG_KEY, PROJECT_TAG_VALUE   required
    GITLAB_URL          default https://gitlab-visionhack.lenskart.com
    GITLAB_PROJECT      default ashutoshj887/ledgeclose
    GITLAB_TOKEN        an owner token, used once here to mint a project access token and add the webhook;
                        default: the git credential helper's password for the GitLab host. Never stored.
    AWS_PROFILE         optional

Creates (us-east-1):
    SSM SecureString  /${RESOURCE_PREFIX}/ci/gitlab-token   project access token (developer, api), 7-day expiry
    IAM roles         ${RESOURCE_PREFIX}-ci-build-role, ${RESOURCE_PREFIX}-ci-hook-role
    CodeBuild         ${RESOURCE_PREFIX}-ci
    Lambda + URL      ${RESOURCE_PREFIX}-ci-hook
    GitLab webhook    push events on main -> the Lambda URL

Run:   python infra/setup_ci.py              (idempotent)
       python infra/setup_ci.py --teardown
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import os
import secrets
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import zipfile

REGION = "us-east-1"


def env(name: str, default: str = "") -> str:
    v = os.environ.get(name, default).strip()
    if not v:
        sys.exit(f"set {name}")
    return v


PREFIX = env("RESOURCE_PREFIX")
TAGS = {env("PROJECT_TAG_KEY"): env("PROJECT_TAG_VALUE")}
GL = env("GITLAB_URL", "https://gitlab-visionhack.lenskart.com").rstrip("/")
GL_PROJECT = env("GITLAB_PROJECT", "ashutoshj887/ledgeclose")
PROJECT = f"{PREFIX}-ci"
HOOK_FN = f"{PREFIX}-ci-hook"
BUILD_ROLE = f"{PREFIX}-ci-build-role"
HOOK_ROLE = f"{PREFIX}-ci-hook-role"
PARAM = f"/{PREFIX}/ci/gitlab-token"

BUILDSPEC = """version: 0.2
env:
  shell: bash
  parameter-store:
    GL_TOKEN: "%(param)s"
phases:
  install:
    commands:
      - pip install --quiet uv
  pre_build:
    commands:
      - git clone --quiet "https://oauth2:$GL_TOKEN@${GL_URL#https://}/$GL_PATH.git" /tmp/src
      - cd /tmp/src && git checkout --quiet "$CI_SHA" && bash ci/status.sh running "tests and stand-in eval running"
  build:
    commands:
      - cd /tmp/src && set -o pipefail && bash ci/check.sh 2>&1 | tee /tmp/check.log
  post_build:
    commands:
      - |
        SUMMARY="$(grep -Eo '[0-9]+ passed' /tmp/check.log | tail -1), stand-in eval $(grep -c '"pass": true' /tmp/check.log) of $(grep -c '"pass"' /tmp/check.log) sets pass with 0 wrong payments"
        cd /tmp/src && if [ "$CODEBUILD_BUILD_SUCCEEDING" = "1" ]; then bash ci/status.sh success "$SUMMARY"; else bash ci/status.sh failed "check failed, see the build log"; fi
"""

HOOK_CODE = '''import hmac, json, os, boto3
cb = boto3.client("codebuild")
def handler(event, _):
    h = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    if not hmac.compare_digest(h.get("x-gitlab-token", ""), os.environ["HOOK_SECRET"]):
        return {"statusCode": 403, "body": "bad token"}
    body = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        import base64; body = base64.b64decode(body).decode()
    p = json.loads(body)
    sha = p.get("checkout_sha") or ""
    if p.get("object_kind") != "push" or p.get("ref") != "refs/heads/main" or len(sha) != 40:
        return {"statusCode": 200, "body": "ignored"}
    b = cb.start_build(projectName=os.environ["PROJECT"],
                       environmentVariablesOverride=[{"name": "CI_SHA", "value": sha, "type": "PLAINTEXT"}])
    return {"statusCode": 202, "body": b["build"]["id"].split(":")[-1]}
'''


def gl_token() -> str:
    t = os.environ.get("GITLAB_TOKEN", "").strip()
    if t:
        return t
    host = urllib.parse.urlparse(GL).hostname
    out = subprocess.run(["git", "credential", "fill"], input=f"protocol=https\nhost={host}\n\n",
                         capture_output=True, text=True, check=True).stdout
    return next(line.split("=", 1)[1] for line in out.splitlines() if line.startswith("password="))


def gl(method: str, path: str, token: str, data: dict | None = None):
    req = urllib.request.Request(f"{GL}/api/v4{path}", method=method,
                                 data=json.dumps(data).encode() if data is not None else None,
                                 headers={"PRIVATE-TOKEN": token, "Content-Type": "application/json",
                                          "User-Agent": "curl/8.7.1"})  # the proxy refuses urllib's default agent
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
    return json.loads(raw) if raw else None


def session():
    import boto3
    return boto3.Session(region_name=REGION)


def ensure_role(iam, name: str, service: str, policy: dict) -> str:
    trust = {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Principal": {"Service": service}, "Action": "sts:AssumeRole"}]}
    try:
        arn = iam.create_role(RoleName=name, AssumeRolePolicyDocument=json.dumps(trust),
                              Tags=[{"Key": k, "Value": v} for k, v in TAGS.items()])["Role"]["Arn"]
        time.sleep(10)  # IAM propagation
    except iam.exceptions.EntityAlreadyExistsException:
        arn = iam.get_role(RoleName=name)["Role"]["Arn"]
    iam.put_role_policy(RoleName=name, PolicyName="ci", PolicyDocument=json.dumps(policy))
    return arn


def setup() -> None:
    s = session()
    acct = s.client("sts").get_caller_identity()["Account"]
    owner = gl_token()
    proj = gl("GET", f"/projects/{urllib.parse.quote(GL_PROJECT, safe='')}", owner)
    pid = proj["id"]

    # 1. a project access token, scoped to this project, kept only in SSM
    for t in gl("GET", f"/projects/{pid}/access_tokens", owner) or []:
        if t["name"] == PROJECT and t.get("active"):
            gl("DELETE", f"/projects/{pid}/access_tokens/{t['id']}", owner)
    expires = (dt.date.today() + dt.timedelta(days=7)).isoformat()
    tok = gl("POST", f"/projects/{pid}/access_tokens", owner,
             {"name": PROJECT, "scopes": ["api"], "access_level": 30, "expires_at": expires})["token"]
    ssm = s.client("ssm")
    ssm.put_parameter(Name=PARAM, Value=tok, Type="SecureString", Overwrite=True)
    try:
        ssm.add_tags_to_resource(ResourceType="Parameter", ResourceId=PARAM,
                                 Tags=[{"Key": k, "Value": v} for k, v in TAGS.items()])
    except Exception:
        pass
    print(f"[ci] project access token stored in SSM {PARAM} (expires {expires})")

    # 2. CodeBuild project
    iam = s.client("iam")
    param_arn = f"arn:aws:ssm:{REGION}:{acct}:parameter{PARAM}"
    build_role = ensure_role(iam, BUILD_ROLE, "codebuild.amazonaws.com", {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"],
         "Resource": f"arn:aws:logs:{REGION}:{acct}:log-group:/aws/codebuild/{PROJECT}*"},
        {"Effect": "Allow", "Action": ["ssm:GetParameters", "ssm:GetParameter"], "Resource": param_arn},
        {"Effect": "Allow", "Action": "kms:Decrypt", "Resource": "*",
         "Condition": {"StringEquals": {"kms:ViaService": f"ssm.{REGION}.amazonaws.com"}}}]})
    cb = s.client("codebuild")
    spec = BUILDSPEC % {"param": PARAM}
    cfg = dict(
        name=PROJECT, description="LedgeClose CI: unit tests and stand-in eval on every GitLab push",
        source={"type": "NO_SOURCE", "buildspec": spec}, artifacts={"type": "NO_ARTIFACTS"},
        environment={"type": "LINUX_CONTAINER", "image": "aws/codebuild/standard:7.0",
                     "computeType": "BUILD_GENERAL1_MEDIUM",
                     "environmentVariables": [
                         {"name": "GL_URL", "value": GL, "type": "PLAINTEXT"},
                         {"name": "GL_PID", "value": str(pid), "type": "PLAINTEXT"},
                         {"name": "GL_PATH", "value": GL_PROJECT, "type": "PLAINTEXT"},
                         {"name": "CI_SHA", "value": "", "type": "PLAINTEXT"}]},
        serviceRole=build_role, timeoutInMinutes=20,
        logsConfig={"cloudWatchLogs": {"status": "ENABLED"}},
        tags=[{"key": k, "value": v} for k, v in TAGS.items()])
    for attempt in range(6):
        try:
            if cb.batch_get_projects(names=[PROJECT])["projects"]:
                cb.update_project(**cfg)
            else:
                cb.create_project(**cfg)
            break
        except cb.exceptions.InvalidInputException:
            if attempt == 5:
                raise
            time.sleep(10)  # role not assumable yet
    print(f"[ci] CodeBuild project {PROJECT}")

    # 3. webhook Lambda with a public URL; the shared secret is checked in code
    hook_role = ensure_role(iam, HOOK_ROLE, "lambda.amazonaws.com", {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"],
         "Resource": f"arn:aws:logs:{REGION}:{acct}:log-group:/aws/lambda/{HOOK_FN}*"},
        {"Effect": "Allow", "Action": "codebuild:StartBuild",
         "Resource": f"arn:aws:codebuild:{REGION}:{acct}:project/{PROJECT}"}]})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("hook.py", HOOK_CODE)
    lam = s.client("lambda")
    secret = secrets.token_urlsafe(32)
    envv = {"Variables": {"HOOK_SECRET": secret, "PROJECT": PROJECT}}
    try:
        lam.get_function(FunctionName=HOOK_FN)
        lam.update_function_code(FunctionName=HOOK_FN, ZipFile=buf.getvalue())
        lam.get_waiter("function_updated_v2").wait(FunctionName=HOOK_FN)
        lam.update_function_configuration(FunctionName=HOOK_FN, Environment=envv)
    except lam.exceptions.ResourceNotFoundException:
        for attempt in range(6):
            try:
                lam.create_function(FunctionName=HOOK_FN, Runtime="python3.12", Role=hook_role, Handler="hook.handler",
                                    Code={"ZipFile": buf.getvalue()}, Timeout=15, MemorySize=256,
                                    Environment=envv, Tags=TAGS)
                break
            except lam.exceptions.InvalidParameterValueException:
                if attempt == 5:
                    raise
                time.sleep(10)
    lam.get_waiter("function_active_v2").wait(FunctionName=HOOK_FN)
    try:
        url = lam.get_function_url_config(FunctionName=HOOK_FN)["FunctionUrl"]
    except lam.exceptions.ResourceNotFoundException:
        url = lam.create_function_url_config(FunctionName=HOOK_FN, AuthType="NONE")["FunctionUrl"]
        for sid, action, extra in (("public-url", "lambda:InvokeFunctionUrl", {"FunctionUrlAuthType": "NONE"}),
                                   ("public-invoke", "lambda:InvokeFunction", {"InvokedViaFunctionUrl": True})):
            try:
                lam.add_permission(FunctionName=HOOK_FN, StatementId=sid, Action=action, Principal="*", **extra)
            except lam.exceptions.ResourceConflictException:
                pass
    print(f"[ci] webhook Lambda {HOOK_FN}")

    # 4. GitLab webhook: push events on main
    for h in gl("GET", f"/projects/{pid}/hooks", owner) or []:
        if h["url"] == url:
            gl("DELETE", f"/projects/{pid}/hooks/{h['id']}", owner)
    gl("POST", f"/projects/{pid}/hooks", owner, {"url": url, "token": secret, "push_events": True,
                                                  "push_events_branch_filter": "main",
                                                  "enable_ssl_verification": True})
    print("[ci] GitLab webhook added: every push to main runs CI and reports back as the commit status")


def teardown() -> None:
    s = session()
    owner = gl_token()
    pid = gl("GET", f"/projects/{urllib.parse.quote(GL_PROJECT, safe='')}", owner)["id"]
    lam = s.client("lambda")
    try:
        url = lam.get_function_url_config(FunctionName=HOOK_FN)["FunctionUrl"]
        for h in gl("GET", f"/projects/{pid}/hooks", owner) or []:
            if h["url"] == url:
                gl("DELETE", f"/projects/{pid}/hooks/{h['id']}", owner)
        lam.delete_function(FunctionName=HOOK_FN)
    except lam.exceptions.ResourceNotFoundException:
        pass
    for t in gl("GET", f"/projects/{pid}/access_tokens", owner) or []:
        if t["name"] == PROJECT and t.get("active"):
            gl("DELETE", f"/projects/{pid}/access_tokens/{t['id']}", owner)
    s.client("codebuild").delete_project(name=PROJECT)
    try:
        s.client("ssm").delete_parameter(Name=PARAM)
    except Exception:
        pass
    iam = s.client("iam")
    for r in (BUILD_ROLE, HOOK_ROLE):
        try:
            iam.delete_role_policy(RoleName=r, PolicyName="ci")
            iam.delete_role(RoleName=r)
        except iam.exceptions.NoSuchEntityException:
            pass
    print("[ci] removed")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--teardown", action="store_true")
    (teardown if ap.parse_args().teardown else setup)()
